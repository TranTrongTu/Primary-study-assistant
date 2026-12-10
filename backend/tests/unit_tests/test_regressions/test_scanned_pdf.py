"""
A scanned PDF (pages that are images, no text layer) is read by the vision model
page by page, so it can be searched like any other document.
"""

import io
from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
from PIL import Image
from pypdf import PdfReader
from sqlmodel import select

from backend.src.core.ai_api import GlobalAPI
from backend.src.core.config import settings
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
        GlobalAPI, "caption_image", AsyncMock(side_effect=lambda _: next(pages))
    ) as caption:
        response = await upload(client, create_interaction_test, scanned_pdf(2))

    validate_status_code(response, 200)
    assert caption.await_count == 2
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
