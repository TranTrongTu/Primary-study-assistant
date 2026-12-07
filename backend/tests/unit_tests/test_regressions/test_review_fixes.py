"""Regressions for the problems found by the code review of the whole project."""

from types import SimpleNamespace

import pytest
from httpx import AsyncClient

from backend.src.core import rate_limit
from backend.src.core.ai_api import GlobalAPI
from backend.src.core.config import settings
from backend.src.exceptions.core import ExceptionRequestValidation_400
from backend.src.models_schema.user.user import User
from backend.src.RAG.augmentation.stitcher.core import continuation
from backend.src.RAG.chunking.base import check_document_length


@pytest.mark.parametrize(
    "previous, following, joined",
    [
        (
            "Phan so la mot phan",
            "mot phan cua don vi",
            "Phan so la mot phan cua don vi",
        ),
        ("so tu nhien", "Phan so", "so tu nhien\nPhan so"),
        ("Cau mot", ". Cau hai", "Cau mot. Cau hai"),
    ],
)
def test_neighbouring_chunks_are_not_fused_or_repeated(previous, following, joined):
    assert previous + continuation(previous, following) == joined


def test_a_huge_document_is_refused(monkeypatch):
    monkeypatch.setattr(settings, "MAX_DOCUMENT_CHARS", 10)

    with pytest.raises(ExceptionRequestValidation_400):
        check_document_length("x" * 11)


async def test_embeddings_are_sent_in_batches(monkeypatch):
    sizes = []

    async def fake(contents):
        sizes.append(len(contents))
        return [[0.0] for _ in contents]

    monkeypatch.setattr(settings, "EMBED_BATCH_SIZE", 2)
    monkeypatch.setitem(
        GlobalAPI.models, settings.MODEL_IN_USE_EMBED, SimpleNamespace(mass_embed=fake)
    )
    # The fixtures replace mass_embed: take the real one back
    vectors = await REAL_MASS_EMBED(["a", "b", "c"])

    assert sizes == [2, 1]
    assert len(vectors) == 3


REAL_MASS_EMBED = GlobalAPI.mass_embed


async def test_failed_sign_ups_do_not_use_the_hourly_slots(
    client: AsyncClient, register_user_test: User, monkeypatch
):
    rate_limit.registrations.clear()
    monkeypatch.setattr(settings, "RATE_LIMIT_REGISTRATIONS_PER_HOUR", 1)
    taken = {
        "username": "again",
        "email": register_user_test.email,
        "password": "long-enough-password",
    }

    for _ in range(3):
        assert (await client.post("/api/user/register", json={})).status_code != 429
        assert (await client.post("/api/user/register", json=taken)).status_code == 409
