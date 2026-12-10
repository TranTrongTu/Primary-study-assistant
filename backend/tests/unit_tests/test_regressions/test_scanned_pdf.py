"""
A scanned PDF (pages that are images, no text layer) is read by the vision model
page by page, so it can be searched like any other document.
"""

import asyncio
import io
from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
from PIL import Image
from pypdf import PdfReader
from sqlmodel import select

from backend.src.core import rate_limit
from backend.src.core.ai_api import PAGE_PROMPT, GlobalAPI
from backend.src.core.config import settings
from backend.src.exceptions.core import ExceptionLLMError_502
from backend.src.models_schema.document.document_analysis import DocumentAnalysisSchema
from backend.src.models_schema.document.document_chunk import DocumentChunk
from backend.src.models_schema.interaction.interaction import Interaction
from backend.src.models_schema.user.user import User
from backend.src.RAG.chunking.PDF import MAX_SCAN_SIDE, page_image
from backend.tests.utils.validators import validate_status_code

ANALYSIS = DocumentAnalysisSchema(
    summary="Bai doc ve con meo.",
    subject_type="VIETNAMESE",
    subject_type_overwrite=False,
    material_recommendations=[],
    question_recommendations=[],
).model_dump_json()


def scanned_pdf(pages: int, size: tuple[int, int] = (400, 300)) -> bytes:
    images = [Image.new("RGB", size, "white") for _ in range(pages)]
    output = io.BytesIO()
    images[0].save(output, format="PDF", save_all=True, append_images=images[1:])
    return output.getvalue()


def with_watermark(pdf: bytes, text: str = "Scanned with CamScanner") -> bytes:
    """Adds one line of real text to every page, as scanning apps do."""
    from pypdf import PdfWriter
    from pypdf.generic import (
        DecodedStreamObject,
        DictionaryObject,
        NameObject,
    )

    writer = PdfWriter(clone_from=io.BytesIO(pdf))
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    for page in writer.pages:
        stream = DecodedStreamObject()
        stream.set_data(f"BT /FW 8 Tf 10 10 Td ({text}) Tj ET".encode())
        resources = page["/Resources"].get_object()
        fonts = resources.setdefault(NameObject("/Font"), DictionaryObject())
        fonts[NameObject("/FW")] = writer._add_object(font)
        contents = page.get_contents()
        data = (contents.get_data() if contents else b"") + b"\n" + stream.get_data()
        new = DecodedStreamObject()
        new.set_data(data)
        page[NameObject("/Contents")] = writer._add_object(new)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


async def upload(client: AsyncClient, interaction: Interaction, pdf: bytes):
    return await client.post(
        f"/api/document/{interaction.id}/upload",
        params={"subject_type": "VIETNAMESE", "subject_type_overwrite": "false"},
        files={"file": ("scan.pdf", pdf, "application/pdf")},
    )


def test_the_page_image_is_a_jpeg_no_larger_than_the_limit():
    page = PdfReader(io.BytesIO(scanned_pdf(1, size=(4000, 3000)))).pages[0]

    image = Image.open(io.BytesIO(page_image(page)))  # type: ignore[arg-type]

    assert image.format == "JPEG"
    assert max(image.size) <= MAX_SCAN_SIDE


@patch.object(GlobalAPI, "generate_document_analysis", AsyncMock(return_value=ANALYSIS))
async def test_each_scanned_page_is_read_and_chunked_in_order(
    client: AsyncClient,
    session,
    register_user_test: User,
    login_user_test: None,
    create_interaction_test: Interaction,
):
    pages = iter(["Con meo ten la Mun.", "Mun thich ngu trua."])
    with patch.object(
        GlobalAPI, "caption_image", AsyncMock(side_effect=lambda *_: next(pages))
    ) as caption:
        response = await upload(client, create_interaction_test, scanned_pdf(2))

    validate_status_code(response, 200)
    assert caption.await_count == 2
    # Pages are transcribed, not described
    assert all(call.args[1] == PAGE_PROMPT for call in caption.await_args_list)
    chunks = (
        (
            await session.execute(
                select(DocumentChunk).order_by(DocumentChunk.document_chunk_index)
            )
        )  # type: ignore[arg-type]
        .scalars()
        .all()
    )
    assert [chunk.content_original for chunk in chunks] == [
        "Con meo ten la Mun.",
        "Mun thich ngu trua.",
    ]
    assert [chunk.document_page_num for chunk in chunks] == [0, 1]


async def test_too_many_scanned_pages_are_refused_before_any_ai_call(
    client: AsyncClient,
    register_user_test: User,
    login_user_test: None,
    create_interaction_test: Interaction,
    monkeypatch,
):
    monkeypatch.setattr(settings, "MAX_OCR_PAGES", 1)
    with patch.object(GlobalAPI, "caption_image", AsyncMock()) as caption:
        response = await upload(client, create_interaction_test, scanned_pdf(2))

    validate_status_code(response, 400)
    assert "2 scanned pages" in response.json()["message"]
    assert caption.await_count == 0


async def test_a_pdf_with_no_readable_text_is_refused(
    client: AsyncClient,
    register_user_test: User,
    login_user_test: None,
    create_interaction_test: Interaction,
):
    with patch.object(GlobalAPI, "caption_image", AsyncMock(return_value="  ")):
        response = await upload(client, create_interaction_test, scanned_pdf(1))

    validate_status_code(response, 400)


@patch.object(GlobalAPI, "generate_document_analysis", AsyncMock(return_value=ANALYSIS))
async def test_a_scan_with_a_watermark_line_is_still_read(
    client: AsyncClient,
    register_user_test: User,
    login_user_test: None,
    create_interaction_test: Interaction,
):
    pdf = with_watermark(scanned_pdf(1))
    assert "CamScanner" in PdfReader(io.BytesIO(pdf)).pages[0].extract_text()

    with patch.object(
        GlobalAPI, "caption_image", AsyncMock(return_value="Con meo ten la Mun.")
    ) as caption:
        response = await upload(client, create_interaction_test, pdf)

    validate_status_code(response, 200)
    assert caption.await_count == 1


async def test_each_scanned_page_counts_as_an_ai_request(
    client: AsyncClient,
    register_user_test: User,
    login_user_test: None,
    create_interaction_test: Interaction,
    monkeypatch,
):
    # The upload counts 1; three scanned pages need 2 more
    monkeypatch.setattr(settings, "RATE_LIMIT_AI_REQUESTS_PER_10_MINUTES", 2)
    with patch.object(GlobalAPI, "caption_image", AsyncMock()) as caption:
        response = await upload(client, create_interaction_test, scanned_pdf(3))

    validate_status_code(response, 429)
    assert caption.await_count == 0


async def test_a_huge_page_image_is_refused_before_decoding(
    client: AsyncClient,
    register_user_test: User,
    login_user_test: None,
    create_interaction_test: Interaction,
    monkeypatch,
):
    monkeypatch.setattr(settings, "MAX_SCAN_PIXELS", 1000)
    with patch.object(GlobalAPI, "caption_image", AsyncMock()) as caption:
        response = await upload(client, create_interaction_test, scanned_pdf(1))

    validate_status_code(response, 400)
    assert "too large" in response.json()["message"]
    assert caption.await_count == 0


@patch.object(GlobalAPI, "generate_document_analysis", AsyncMock(return_value=ANALYSIS))
async def test_one_failed_page_stops_the_pages_still_waiting(
    client: AsyncClient,
    register_user_test: User,
    login_user_test: None,
    create_interaction_test: Interaction,
    monkeypatch,
):
    monkeypatch.setattr(settings, "MAX_CONCURRENT_LLM_CALLS", 1)
    calls = []

    async def fail_first(*_):
        calls.append(1)
        await asyncio.sleep(0.01)  # a model call takes time
        if len(calls) == 1:
            raise ExceptionLLMError_502("vision model down")
        return "Trang khac"

    with patch.object(GlobalAPI, "caption_image", AsyncMock(side_effect=fail_first)):
        response = await upload(client, create_interaction_test, scanned_pdf(3))

    validate_status_code(response, 502)
    # The page waiting behind the semaphore may start; the last one never does
    assert len(calls) < 3


def test_waiting_for_several_requests_counts_from_the_oldest_needed():
    now = [0.0]
    limiter = rate_limit.SlidingWindowLimiter(lambda: 3, 100, clock=lambda: now[0])
    for at in (0, 10, 20):
        now[0] = at
        limiter.record("u")
    now[0] = 30

    assert limiter.wait_for("u", 0) is None
    assert limiter.wait_for("u", 2) == 80  # the 2nd event leaves at 110
    assert limiter.wait_for("u", 4) == 100  # more than the window ever allows
