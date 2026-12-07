"""
The /health endpoint backs the container HEALTHCHECK, so it has to reflect the
database: 200 when a query works, 503 when it does not.
"""

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from backend.src import main
from backend.src.core.database import get_async_session


@pytest.fixture(autouse=True)
def forget_cached_health(monkeypatch):
    monkeypatch.setattr(main, "_healthy_until", 0.0)


async def test_health_ok_when_database_answers(client: AsyncClient):
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_health_503_when_database_is_unreachable(
    app: FastAPI, client: AsyncClient
):
    class BrokenSession:
        async def execute(self, *args, **kwargs):
            raise ConnectionError("database is down")

    async def broken_session():
        yield BrokenSession()

    app.dependency_overrides[get_async_session] = broken_session

    response = await client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}


async def test_health_is_not_in_the_openapi_schema(client: AsyncClient):
    schema = (await client.get("/openapi.json")).json()

    assert "/health" not in schema["paths"]
    assert "/ping" not in schema["paths"]


@pytest.mark.parametrize("method", ["GET", "HEAD"])
async def test_ping_answers_without_the_database(
    app: FastAPI, client: AsyncClient, method: str
):
    async def no_session():
        raise AssertionError("/ping must not open a database session")
        yield

    app.dependency_overrides[get_async_session] = no_session

    response = await client.request(method, "/ping")

    assert response.status_code == 200


async def test_repeated_health_calls_do_not_query_again(
    app: FastAPI, client: AsyncClient
):
    await client.get("/health")

    async def broken_session():
        yield None  # any query would fail

    app.dependency_overrides[get_async_session] = broken_session

    assert (await client.get("/health")).status_code == 200
