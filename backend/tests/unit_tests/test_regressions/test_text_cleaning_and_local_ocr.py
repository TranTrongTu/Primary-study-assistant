"""
Extracted text is cleaned before chunking, scanned PDF pages are drawn whole, and
Tesseract can read a page on the server, asking the vision model only when unsure.

The tests of the system programs (pdftoppm, Tesseract) are skipped where they are not
installed; CI and the Docker image have them.
"""

import io
import unicodedata
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from PIL import Image, ImageDraw, ImageFont
from sqlmodel import select

from backend.src.core.ai_api import GlobalAPI
from backend.src.core.config import settings
from backend.src.models_schema.document.document_chunk import DocumentChunk
from backend.src.models_schema.interaction.interaction import Interaction
from backend.src.models_schema.user.user import User
from backend.src.RAG.chunking import PDF, local_ocr
from backend.src.RAG.chunking.clean import clean_text, drop_repeated_lines
from backend.tests.unit_tests.test_regressions.test_scanned_pdf import (
    ANALYSIS,
    scanned_pdf,
    upload,
)
from backend.tests.utils.validators import validate_status_code

needs_pdftoppm = pytest.mark.skipif(
    not local_ocr.available("pdftoppm"), reason="pdftoppm is not installed"
)
needs_tesseract = pytest.mark.skipif(
    not local_ocr.available("tesseract"), reason="tesseract is not installed"
)
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


# ----- Cleaning ----- #


def test_letters_stored_two_ways_become_the_same_text():
    decomposed = unicodedata.normalize("NFD", "Tiếng Việt")

    assert decomposed != "Tiếng Việt"
    assert clean_text(decomposed) == "Tiếng Việt"


def test_invisible_characters_spaces_and_blank_lines_are_tidied():
    messy = "Con\u200b mèo\u00a0\u00a0 Mun\t ngủ.  \r\n\n\n\n Bài\ufeff 2 "

    assert clean_text(messy) == "Con mèo Mun ngủ.\n\nBài 2"


def test_a_header_and_page_number_on_every_page_are_removed():
    content = {1: "Con mèo Mun.", 2: "Chú gà trống.", 3: "Bé Na.", 4: "Hết bài."}
    pages = {n: f"Tiếng Việt 3 - Trang {n}\n{line}\n{n}" for n, line in content.items()}

    assert drop_repeated_lines(pages) == content


def test_repeated_exercise_lines_are_kept():
    # A sum is never taken for a header; a short label on every page is
    pages = {n: f"{n} + 2 = {n + 2}\nBài tập {n}" for n in range(1, 5)}

    assert drop_repeated_lines(pages)[1] == "1 + 2 = 3"
    assert drop_repeated_lines({1: "Trang 1\nA", 2: "Trang 2\nB"}) == {
        1: "Trang 1\nA",
        2: "Trang 2\nB",
    }


@patch.object(GlobalAPI, "generate_document_analysis", AsyncMock(return_value=ANALYSIS))
async def test_an_uploaded_text_file_is_stored_cleaned(
    client: AsyncClient,
    session,
    register_user_test: User,
    login_user_test: None,
    create_interaction_test: Interaction,
):
    content = unicodedata.normalize("NFD", "Con  gà   trống\u200b gáy.")
    response = await client.post(
        f"/api/document/{create_interaction_test.id}/upload",
        params={"subject_type": "VIETNAMESE", "subject_type_overwrite": "false"},
        files={"file": ("bai.txt", content.encode(), "text/plain")},
    )

    validate_status_code(response, 200)
    chunk = (await session.execute(select(DocumentChunk))).scalars().one()
    assert chunk.content_original == "Con gà trống gáy."


# ----- Whole pages ----- #


def strips_pdf() -> bytes:
    """One page stored as two image strips, as some scanners save it."""
    from pypdf import PdfReader, PdfWriter

    top, bottom = Image.new("RGB", (400, 150), "red"), Image.new("RGB", (400, 150))
    halves = []
    for image in (top, bottom):
        output = io.BytesIO()
        image.save(output, format="PDF")
        halves.append(PdfReader(io.BytesIO(output.getvalue())).pages[0])
    writer = PdfWriter()
    page = writer.add_blank_page(400, 300)
    page.merge_translated_page(halves[0], 0, 150)
    page.merge_translated_page(halves[1], 0, 0)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


@needs_pdftoppm
def test_a_page_of_two_image_strips_is_drawn_whole():
    image = Image.open(
        io.BytesIO(local_ocr.render_pages(strips_pdf(), [0], 800)[0])
    ).convert("RGB")

    assert image.size == (800, 600)
    assert image.getpixel((400, 100))[0] > 200  # red top strip
    assert image.getpixel((400, 500))[0] < 50  # black bottom strip


# ----- Tesseract ----- #


def page_with(text: str) -> bytes:
    page = Image.new("RGB", (1240, 400), "white")
    ImageDraw.Draw(page).text(
        (60, 60), text, font=ImageFont.truetype(FONT, 40), fill="black"
    )
    output = io.BytesIO()
    page.save(output, format="JPEG", quality=90)
    return output.getvalue()


@needs_tesseract
@pytest.mark.skipif(not __import__("os").path.exists(FONT), reason="no DejaVu font")
def test_tesseract_reads_a_vietnamese_page():
    text, confidence = local_ocr.read_text(
        page_with("Bé Na học lớp Một ở xã Long Hòa.")
    )

    assert "Long Hòa" in text
    assert confidence > 80


async def test_a_page_tesseract_is_sure_of_never_reaches_the_model(monkeypatch):
    monkeypatch.setattr(settings, "OCR_ENGINE", "TESSERACT")
    monkeypatch.setattr(local_ocr, "available", lambda program: True)
    monkeypatch.setattr(local_ocr, "read_text", lambda image: ("Chữ " * 30, 97.0))

    with patch.object(GlobalAPI, "caption_image", AsyncMock()) as caption:
        text = await PDF.read_scanned_page(b"image")

    assert text.startswith("Chữ")
    assert caption.await_count == 0


@pytest.mark.parametrize("read", [("Chữ " * 30, 90.0), ("Chữ", 99.0)])
async def test_an_unsure_or_almost_empty_reading_goes_to_the_model(monkeypatch, read):
    monkeypatch.setattr(settings, "OCR_ENGINE", "TESSERACT")
    monkeypatch.setattr(local_ocr, "available", lambda program: True)
    monkeypatch.setattr(local_ocr, "read_text", lambda image: read)

    with patch.object(GlobalAPI, "caption_image", AsyncMock(return_value="Model")):
        assert await PDF.read_scanned_page(b"image") == "Model"


async def test_the_default_engine_is_the_vision_model(monkeypatch):
    called = []
    monkeypatch.setattr(local_ocr, "read_text", lambda image: called.append(1))

    with patch.object(GlobalAPI, "caption_image", AsyncMock(return_value="Model")):
        assert await PDF.read_scanned_page(b"image") == "Model"
    assert settings.OCR_ENGINE == "VISION_MODEL"
    assert called == []


@patch.object(GlobalAPI, "generate_document_analysis", AsyncMock(return_value=ANALYSIS))
async def test_a_scanned_upload_works_with_tesseract(
    client: AsyncClient,
    register_user_test: User,
    login_user_test: None,
    create_interaction_test: Interaction,
    monkeypatch,
):
    installed = local_ocr.available
    monkeypatch.setattr(settings, "OCR_ENGINE", "TESSERACT")
    monkeypatch.setattr(
        local_ocr,
        "available",
        lambda program: program == "tesseract" or installed(program),
    )
    monkeypatch.setattr(
        local_ocr, "read_text", lambda image: ("Con mèo Mun. " * 5, 97.0)
    )

    with patch.object(GlobalAPI, "caption_image", AsyncMock()) as caption:
        response = await upload(client, create_interaction_test, scanned_pdf(2))

    validate_status_code(response, 200)
    assert caption.await_count == 0
