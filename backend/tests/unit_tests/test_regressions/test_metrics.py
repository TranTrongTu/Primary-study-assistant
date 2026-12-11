"""
/metrics for Prometheus: closed unless a token is set, low-cardinality labels, and the
AI providers' calls counted.
"""

from types import SimpleNamespace

import pytest
from httpx import AsyncClient

from backend.src.core import metrics
from backend.src.core.config import settings
from backend.src.core.llm_retry import call_with_retries


def sample(name: str, **labels: str) -> float:
    return metrics.registry.get_sample_value(name, labels) or 0.0


@pytest.fixture
def token(monkeypatch) -> str:
    monkeypatch.setattr(settings, "METRICS_TOKEN", "test-metrics-token")
    return "test-metrics-token"


async def test_the_endpoint_does_not_exist_without_a_token(
    client: AsyncClient, monkeypatch
):
    monkeypatch.setattr(settings, "METRICS_TOKEN", "")

    response = await client.get("/metrics")

    assert response.status_code == 404


@pytest.mark.parametrize("header", [None, "Bearer wrong", "test-metrics-token"])
async def test_the_wrong_token_is_refused(
    client: AsyncClient, token: str, header: str | None
):
    headers = {"Authorization": header} if header else {}

    response = await client.get("/metrics", headers=headers)

    assert response.status_code == 401


async def test_the_right_token_gets_the_numbers(client: AsyncClient, token: str):
    response = await client.get(
        "/metrics", headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "http_requests_total" in response.text


async def test_the_metrics_endpoint_is_not_in_the_openapi_schema(client: AsyncClient):
    schema = (await client.get("/openapi.json")).json()

    assert "/metrics" not in schema["paths"]


async def test_a_request_is_counted_by_route_and_status(client: AsyncClient):
    labels = {"method": "GET", "route": "/ping", "status": "200"}
    before = sample("http_requests_total", **labels)

    await client.get("/ping")

    assert sample("http_requests_total", **labels) == before + 1


async def test_a_route_with_parameters_is_counted_under_its_template(
    client: AsyncClient,
):
    template = "/api/document/{interaction_id}/{document_id}"
    before = {
        status: sample(
            "http_requests_total", method="GET", route=template, status=status
        )
        for status in ("401", "403")
    }

    response = await client.get("/api/document/123456/654321")

    status = str(response.status_code)
    assert status in before
    assert (
        sample("http_requests_total", method="GET", route=template, status=status)
        == before[status] + 1
    )
    assert "123456" not in metrics.render().decode()


async def test_urls_that_match_nothing_share_one_label(client: AsyncClient):
    labels = {"method": "GET", "route": "unmatched", "status": "404"}
    before = sample("http_requests_total", **labels)

    await client.get("/wp-login.php")
    await client.get("/.env")

    assert sample("http_requests_total", **labels) == before + 2
    assert "wp-login" not in metrics.render().decode()


async def test_scraping_does_not_count_itself(client: AsyncClient, token: str):
    labels = {"method": "GET", "route": "/metrics", "status": "200"}

    await client.get("/metrics", headers={"Authorization": f"Bearer {token}"})

    assert sample("http_requests_total", **labels) == 0.0


async def test_an_ai_call_is_counted_with_its_tokens():
    labels = {"provider": "google", "operation": "chat", "model": "metrics-model"}
    ok = {**labels, "outcome": "ok"}
    before_calls = sample("llm_calls_total", **ok)
    before_in = sample("llm_tokens_total", **labels, direction="input")
    before_out = sample("llm_tokens_total", **labels, direction="output")

    async def answer(model: str):
        return SimpleNamespace(
            usage_metadata=SimpleNamespace(
                prompt_token_count=70, candidates_token_count=30
            )
        )

    await call_with_retries(answer, ["metrics-model"], "google", "chat")

    assert sample("llm_calls_total", **ok) == before_calls + 1
    assert sample("llm_tokens_total", **labels, direction="input") == before_in + 70
    assert sample("llm_tokens_total", **labels, direction="output") == before_out + 30
    assert sample("llm_answer_duration_seconds_count", **labels) >= 1


async def test_ids_written_in_different_ways_do_not_make_new_series(
    client: AsyncClient,
):
    template = "/api/document/{interaction_id}/{document_id}"

    await client.get("/api/document/1/2")
    await client.get("/api/document/0001/00002")

    assert "/0001" not in metrics.render().decode()
    assert "/00002" not in metrics.render().decode()
    total = sum(
        sample("http_requests_total", method="GET", route=template, status=status)
        for status in ("401", "403")
    )
    assert total >= 2


def test_a_path_converter_that_spans_segments_falls_back_to_the_route_path():
    scope = {
        "path": "/files/a/b/c.txt",
        "route": SimpleNamespace(path="/files/{name:path}"),
    }

    assert metrics.route_template(scope) == "/files/{name:path}"  # type: ignore[arg-type]
