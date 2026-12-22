"""
Fixes from a second review of the RAG pipeline: unusual files, failed AI calls, pages
named in a question, repeated files and the context used for grading.
"""

import io
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from pypdf import PdfReader, PdfWriter
from sqlmodel import select

from backend.src.core import rate_limit
from backend.src.core.ai_api import (
    PAGE_PROMPT,
    PICTURE_PROMPT,
    GeminiKeysManager,
    GlobalAPI,
)
from backend.src.core.config import settings
from backend.src.exceptions.core import (
    ExceptionExternalService_503,
    ExceptionRequest_400,
)
from backend.src.models_schema.activity.study_activity import StudyActivityInput
from backend.src.models_schema.document.document import Document
from backend.src.models_schema.document.document_chunk import DocumentChunk
from backend.src.models_schema.interaction.interaction import Interaction
from backend.src.models_schema.miscellaneous.enums import (
    DocumentType,
    StudyActivityFormat,
    SubjectType,
)
from backend.src.models_schema.user.user import User
from backend.src.RAG.augmentation.formatters.conversations.core import (
    conversations_formatter,
)
from backend.src.RAG.augmentation.prompts_formatting import base_prompts
from backend.src.RAG.chunking.base import smart_splitter
from backend.src.RAG.chunking.clean import clean_text
from backend.src.RAG.retrieval.core import retrieval, retrieval_for_questions
from backend.src.RAG.retrieval.prompt_rewrite import rewrite_prompt
from backend.src.RAG.retrieval.RRF import RRF
from backend.src.services.study_activity import create_study_activity
from backend.tests.unit_tests.test_regressions.test_scanned_pdf import (
    ANALYSIS,
    scanned_pdf,
    upload,
    with_watermark,
)
from backend.tests.utils.validators import validate_status_code

LESSON = "This page has a chart and enough text that can be copied from it."
analysis = patch.object(
    GlobalAPI, "generate_document_analysis", AsyncMock(return_value=ANALYSIS)
)


@pytest.fixture(autouse=True)
def fresh_limits():
    for limiter in rate_limit.ALL_LIMITERS:
        limiter.clear()


async def saved_chunks(session) -> list[DocumentChunk]:
    query = select(DocumentChunk).order_by(DocumentChunk.id)  # type: ignore[arg-type]
    return list((await session.execute(query)).scalars().all())


# ----- READING FILES ----- #


@analysis
async def test_a_blank_scanned_page_does_not_fail_the_upload(
    client: AsyncClient,
    session,
    register_user_test: User,
    login_user_test: None,
    create_interaction_test: Interaction,
):
    pages = AsyncMock(side_effect=["Trang dau.", ExceptionRequest_400(), "Trang ba."])
    with patch.object(GlobalAPI, "caption_image", pages):
        response = await upload(client, create_interaction_test, scanned_pdf(3))

    validate_status_code(response, 200)
    assert len(await saved_chunks(session)) == 2


def test_nul_is_removed():
    assert clean_text("phân\x00 số") == "phân số"


@pytest.mark.parametrize("kind", ["locked", "damaged"])
async def test_an_unreadable_pdf_is_explained(
    kind: str,
    client: AsyncClient,
    register_user_test: User,
    login_user_test: None,
    create_interaction_test: Interaction,
):
    pdf = b"%PDF-1.4\n garbage"
    if kind == "locked":
        writer = PdfWriter(clone_from=PdfReader(io.BytesIO(scanned_pdf(1))))
        writer.encrypt("secret", algorithm="RC4-128")
        output = io.BytesIO()
        writer.write(output)
        pdf = output.getvalue()

    response = await upload(client, create_interaction_test, pdf)

    validate_status_code(response, 400)
    assert "password" in response.json()["message"]


@analysis
async def test_a_page_in_an_old_font_is_read_by_the_vision_model(
    client: AsyncClient,
    session,
    register_user_test: User,
    login_user_test: None,
    create_interaction_test: Interaction,
):
    pdf = with_watermark(scanned_pdf(1), LESSON).replace(b"/Helvetica", b"/.VnTimeXX")
    with patch.object(
        GlobalAPI, "caption_image", AsyncMock(return_value="Tiếng Việt")
    ) as caption:
        response = await upload(client, create_interaction_test, pdf)

    validate_status_code(response, 200)
    assert caption.await_args is not None
    assert caption.await_args.args[1] == PAGE_PROMPT
    assert [c.content_original for c in await saved_chunks(session)] == ["Tiếng Việt"]


@pytest.mark.parametrize(
    "answer, saved",
    [
        ("Lớp 3A: 12 quyển", f"{LESSON}\n\nLớp 3A: 12 quyển"),
        ("NONE", LESSON),
        (ExceptionExternalService_503("down"), LESSON),
    ],
)
@analysis
async def test_pictures_next_to_text_are_described(
    answer,
    saved: str,
    client: AsyncClient,
    session,
    register_user_test: User,
    login_user_test: None,
    create_interaction_test: Interaction,
):
    pdf = with_watermark(scanned_pdf(1), LESSON)
    with patch.object(
        GlobalAPI, "caption_image", AsyncMock(side_effect=[answer])
    ) as caption:
        response = await upload(client, create_interaction_test, pdf)

    validate_status_code(response, 200)
    assert caption.await_args is not None
    assert caption.await_args.args[1] == PICTURE_PROMPT
    assert [c.content_original for c in await saved_chunks(session)] == [saved]


@analysis
async def test_pictures_never_block_an_upload(
    client: AsyncClient,
    register_user_test: User,
    login_user_test: None,
    create_interaction_test: Interaction,
    monkeypatch,
):
    # Longer than a header, which would be removed when it is on every page
    pdf = with_watermark(scanned_pdf(7), f"{LESSON} {LESSON}")
    with patch.object(
        GlobalAPI, "caption_image", AsyncMock(return_value="NONE")
    ) as caption:
        validate_status_code(await upload(client, create_interaction_test, pdf), 200)
        assert caption.await_count == settings.MAX_PICTURE_PAGES

        # No AI requests left for the pictures: the text is saved without them
        monkeypatch.setattr(settings, "RATE_LIMIT_AI_REQUESTS_PER_10_MINUTES", 8)
        validate_status_code(await upload(client, create_interaction_test, pdf), 200)
        assert caption.await_count == settings.MAX_PICTURE_PAGES


async def test_a_failed_analysis_keeps_the_document(
    client: AsyncClient,
    session,
    register_user_test: User,
    login_user_test: None,
    create_interaction_test: Interaction,
):
    with patch.object(
        GlobalAPI, "generate_document_analysis", AsyncMock(return_value="not json")
    ):
        response = await upload(client, create_interaction_test, scanned_pdf(1))

    validate_status_code(response, 200)
    assert response.json()[1] is None
    assert len(await saved_chunks(session)) == 1


def test_numbers_are_not_cut_at_their_dot():
    text = "Xã có 12.000 người và 3.500 học sinh, " * 40

    chunks = smart_splitter.split_text(text)

    assert len(chunks) > 1
    assert not any(chunk.startswith(".") for chunk in chunks)


# ----- AI CALLS AND PROMPTS ----- #


def test_every_key_keeps_its_client_and_has_a_timeout():
    manager = GeminiKeysManager(["key-a", "key-b"])
    first = manager.client

    manager.rotate()
    assert manager.client is not first
    manager.rotate()
    assert manager.client is first
    timeout = first._api_client._http_options.timeout
    assert timeout == settings.GEMINI_TIMEOUT_SECONDS * 1000


@pytest.mark.parametrize("result", [ExceptionRequest_400(), " \n"])
async def test_a_failed_rewrite_searches_with_the_question_itself(result):
    with patch.object(GlobalAPI, "rewrite_prompt", AsyncMock(side_effect=[result])):
        assert await rewrite_prompt("phân số là gì", "") == "phân số là gì"


@pytest.mark.parametrize(
    "prompt",
    [
        base_prompts.ANSWER_GENERATION_BASE_PROMPT,
        base_prompts.STUDY_ACTIVITY_BASE_PROMPT,
    ],
)
def test_the_prompt_describes_the_order_of_the_history(prompt: str):
    history = conversations_formatter(
        SimpleNamespace(created_at="", interaction_id=1, prompt=p, answer="")  # type: ignore[misc]
        for p in ("oldest", "newest")
    )

    assert history.index("#1") < history.index("oldest") < history.index("#2")
    assert "highest number is" in prompt
    assert "Conversation 1 is" not in prompt


# ----- SEARCH ----- #


def vector(position: int) -> list[float]:
    return [float(i == position) for i in range(1024)]


async def add_document(
    session, interaction: Interaction, pages: list[str], starts_at: int = 1
) -> Document:
    document = Document(
        name="book",
        interaction_id=interaction.id,
        page_starts_at=starts_at,
        type=DocumentType.PDF,
        subject_type=None,
        text="",
        created_at=datetime.now(timezone.utc),
    )
    session.add(document)
    await session.flush()
    session.add_all(
        DocumentChunk(
            document_id=document.id,
            content_original=text,
            content_embedded=vector(n),
            document_page_num=n,
            document_chunk_index=n,
        )
        for n, text in enumerate(pages)
    )
    await session.commit()
    return document


def test_repeated_text_takes_one_place():
    copies = [
        DocumentChunk(id=n, content_original=f"p{n % 6}", content_embedded=[])
        for n in (6, 0, 7, 1, 8, 2, 9, 3, 10, 4)
    ]

    assert [c.id for c in RRF(copies, copies)] == [0, 1, 2, 3, 4]


async def test_a_named_page_is_always_found(
    session, register_user_test: User, create_interaction_test: Interaction
):
    pages = [f"Bài 2: nội dung số {n}" for n in range(30)]
    await add_document(session, create_interaction_test, pages, starts_at=5)

    async def search(question: str) -> list[int | None]:
        chunks = await retrieval(
            session, create_interaction_test, question, vector(0), None
        )
        return [chunk.document_page_num for chunk in chunks]

    # Page 30 of the book is the 26th page of the file
    assert 25 in await search("Giúp mình bài 2 trang 30")
    assert 25 not in await search("Giúp mình bài 2")


async def test_an_exercise_is_searched_question_by_question_in_its_document(
    session, register_user_test: User, create_interaction_test: Interaction
):
    names = ["mèo", "chó", "phân số", "hình tròn", "động từ", "so sánh"] * 4
    source = await add_document(
        session, create_interaction_test, [f"{w} {n}" for n, w in enumerate(names)]
    )
    await add_document(session, create_interaction_test, ["khác"] * 3)

    chunks = await retrieval_for_questions(
        session,
        create_interaction_test,
        ["mèo 0", "so sánh 23"],
        [vector(0), vector(23)],
        source.id,
    )

    assert {chunk.document_id for chunk in chunks} == {source.id}
    assert {0, 23} <= {chunk.document_page_num for chunk in chunks}


@pytest.mark.parametrize("asked", ["own", "none", "foreign"])
async def test_a_quiz_remembers_its_document(
    asked: str,
    session,
    register_user_test: User,
    create_interaction_test: Interaction,
):
    source = await add_document(session, create_interaction_test, ["mèo"])
    # The website sends 0 for "all documents"
    document_id = {"own": source.id, "none": 0, "foreign": 999_999}[asked]
    quiz = {
        "name": "Thẻ",
        "description": "d",
        "activity_items": [{"front": "mèo", "back": "cat"}],
    }
    with patch.object(
        GlobalAPI, "generate_material", AsyncMock(return_value=json.dumps(quiz))
    ):
        activity = await create_study_activity(
            register_user_test,
            session,
            datetime.now(timezone.utc),
            create_interaction_test,
            StudyActivityInput(
                prompt="Tạo thẻ",
                activity_format=StudyActivityFormat.FLASHCARDS,
                subject_type=SubjectType.ENGLISH,
                document_id=document_id,
            ),
        )

    assert activity.document_id == (source.id if asked == "own" else None)
