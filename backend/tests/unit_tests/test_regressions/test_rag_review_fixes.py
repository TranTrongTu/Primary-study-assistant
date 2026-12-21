"""
Fixes from a review of the RAG pipeline: the whole PDF reaches pdftoppm, exercise
titles are not taken for headers, and every chunk gets its own vector.
"""

import io
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from httpx import AsyncClient
from PIL import Image

from backend.src.core.ai_api import CloudFlareAPI
from backend.src.exceptions.core import ExceptionLLMError_502
from backend.src.models_schema.interaction.interaction import Interaction
from backend.src.models_schema.user.user import User
from backend.src.RAG.chunking import local_ocr
from backend.src.RAG.chunking.clean import drop_repeated_lines
from backend.tests.unit_tests.test_regressions.test_scanned_pdf import (
    ANALYSIS,
    scanned_pdf,
    upload,
)
from backend.tests.utils.validators import validate_status_code


def jpeg() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(output, format="JPEG")
    return output.getvalue()


@patch(
    "backend.src.core.ai_api.GlobalAPI.generate_document_analysis",
    AsyncMock(return_value=ANALYSIS),
)
async def test_pdftoppm_gets_the_whole_pdf(
    client: AsyncClient,
    register_user_test: User,
    login_user_test: None,
    create_interaction_test: Interaction,
):
    pdf = scanned_pdf(1)
    render = MagicMock(return_value={0: jpeg()})

    with (
        patch.object(local_ocr, "available", return_value=True),
        patch.object(local_ocr, "render_pages", render),
    ):
        response = await upload(client, create_interaction_test, pdf)

    validate_status_code(response, 200)
    assert render.call_args.args[0] == pdf


def test_exercise_titles_on_every_page_are_kept():
    pages = {n: f"Bài {n}\nĐọc đoạn {n}.\nTrả lời câu {n}." for n in range(1, 5)}

    assert drop_repeated_lines(pages) == pages


def test_a_header_line_repeated_inside_a_page_is_kept():
    pages = {n: f"Tiếng Việt 3\nA{n}\nB{n}\nC{n}\nD{n}" for n in range(1, 4)}
    pages[1] = "Tiếng Việt 3\nA1\nTiếng Việt 3\nC1\nD1"

    assert drop_repeated_lines(pages)[1] == "A1\nTiếng Việt 3\nC1\nD1"


def cloudflare_reply(drop_last: bool = False):
    async def post(url, headers, json):
        vectors = [[float(text)] for text in json["text"]]
        return httpx.Response(
            200,
            json={"result": {"data": vectors[:-1] if drop_last else vectors}},
            request=httpx.Request("POST", url),
        )

    return AsyncMock(side_effect=post)


async def test_many_chunks_are_embedded_in_batches_and_in_order():
    contents = [str(i) for i in range(120)]

    with patch.object(httpx.AsyncClient, "post", cloudflare_reply()) as post:
        vectors = await CloudFlareAPI.mass_embed(contents)

    assert vectors == [[float(i)] for i in range(120)]
    assert post.await_count > 1
    assert all(len(call.kwargs["json"]["text"]) <= 50 for call in post.await_args_list)


async def test_a_missing_vector_fails_the_upload():
    with (
        patch.object(httpx.AsyncClient, "post", cloudflare_reply(drop_last=True)),
        pytest.raises(ExceptionLLMError_502),
    ):
        await CloudFlareAPI.mass_embed(["1", "2", "3"])
