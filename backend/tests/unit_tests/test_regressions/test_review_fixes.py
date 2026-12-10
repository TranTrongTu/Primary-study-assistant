"""Regressions for the problems found by the code review of the whole project."""

import asyncio
from types import SimpleNamespace

import pytest
from httpx import AsyncClient

from backend.src.core import rate_limit
from backend.src.core.ai_api import GlobalAPI
from backend.src.core.config import settings
from backend.src.exceptions.core import ExceptionRequestValidation_400
from backend.src.models_schema.user.user import User
from backend.src.RAG.augmentation.stitcher.core import continuation
from backend.src.RAG.chunking.base import check_document_length, gather_or_cancel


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


async def test_one_address_cannot_take_every_sign_up_slot(
    client: AsyncClient, monkeypatch
):
    rate_limit.registrations.clear()
    rate_limit.registrations_per_ip.clear()
    monkeypatch.setattr(settings, "RATE_LIMIT_REGISTRATIONS_PER_IP_PER_HOUR", 1)

    async def register(number: int, ip: str) -> int:
        response = await client.post(
            "/api/user/register",
            json={
                "username": f"u{number}",
                "email": f"u{number}@example.com",
                "password": "long-enough-password",
            },
            headers={"cf-connecting-ip": ip},
        )
        return response.status_code

    assert await register(1, "10.0.0.1") == 200
    assert await register(2, "10.0.0.1") == 429
    assert await register(3, "10.0.0.2") == 200


@pytest.mark.parametrize("chunked", [False, True])
async def test_a_huge_request_body_is_refused(
    client: AsyncClient, monkeypatch, chunked: bool
):
    monkeypatch.setattr(settings, "MAX_UPLOAD_BYTES", 0)
    body = b"x" * (2 * 1024 * 1024)

    async def pieces():
        for start in range(0, len(body), 65536):
            yield body[start : start + 65536]

    response = await client.post(
        "/api/user/register",
        content=pieces() if chunked else body,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 413


async def test_a_failure_cancels_the_other_ai_call():
    cancelled = asyncio.Event()

    async def slow():
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    async def broken():
        await asyncio.sleep(0)
        raise RuntimeError("embedding failed")

    with pytest.raises(RuntimeError):
        await gather_or_cancel(broken(), slow())

    assert cancelled.is_set()
