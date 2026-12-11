"""
Numbers for Prometheus: how the API behaves and what the AI providers do.

Scraped from /metrics (see main.py), which is closed unless METRICS_TOKEN is set. The
counters live in the memory of the process and start again at zero after a restart,
which Prometheus handles; with several worker processes they would have to be merged.

Labels are kept to a few known values on purpose: a label that can take as many values
as there are users or URLs makes the data grow without limit.
"""

import time

from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest
from starlette.types import ASGIApp, Message, Receive, Scope, Send

registry = CollectorRegistry()

http_requests = Counter(
    "http_requests_total",
    "Requests answered, by route template (/api/user/{id}, never the real URL).",
    ["method", "route", "status"],
    registry=registry,
)
http_request_seconds = Histogram(
    "http_request_duration_seconds",
    "Time from the request to the end of the response.",
    ["method", "route"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
    registry=registry,
)
llm_calls = Counter(
    "llm_calls_total",
    "Requests to an AI provider, one per attempt.",
    ["provider", "operation", "model", "outcome"],
    registry=registry,
)
llm_answer_seconds = Histogram(
    "llm_answer_duration_seconds",
    "Time until a model answered, retries and waiting for another model included.",
    ["provider", "operation", "model"],
    buckets=(0.5, 1, 2, 5, 10, 20, 40, 80),
    registry=registry,
)
llm_tokens = Counter(
    "llm_tokens_total",
    "Tokens the providers reported.",
    ["provider", "operation", "model", "direction"],
    registry=registry,
)

# Routes that are not worth counting: the keep-alive ping would fill the graphs
_NOT_COUNTED = {"/metrics"}


def record_llm_call(
    provider: str,
    operation: str,
    model: str,
    outcome: str,
    seconds: float,
    input_tokens: int | None,
    output_tokens: int | None,
) -> None:
    llm_calls.labels(provider, operation, model, outcome).inc()
    if outcome != "ok":
        return
    llm_answer_seconds.labels(provider, operation, model).observe(seconds)
    for direction, tokens in (("input", input_tokens), ("output", output_tokens)):
        if isinstance(tokens, int):
            llm_tokens.labels(provider, operation, model, direction).inc(tokens)


def render() -> bytes:
    return generate_latest(registry)


def route_template(scope: Scope) -> str:
    """
    "/api/document/{interaction_id}/{document_id}" for a request to
    /api/document/7/12, and "unmatched" for a URL that no route handles.

    A router included with a prefix reports only the part after the prefix, so the
    prefix is taken from the URL itself: the segments in front of the ones the route
    describes. Those come from the router, never from the visitor.
    """
    route_path = getattr(scope.get("route"), "path", None)
    if not route_path:
        return "unmatched"
    if ":path}" in route_path:  # one parameter spans several segments: no way to count
        return route_path
    actual = scope["path"].split("/")
    own_segments = len(route_path.split("/")) - 1
    return "/".join(actual[: len(actual) - own_segments]) + route_path


class MetricsMiddleware:
    """Counts every HTTP request and times it. Pure ASGI: it does not buffer bodies."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in _NOT_COUNTED:
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        status = 500  # an exception that never reached a response

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            # The route is known only after routing; a URL that matched nothing
            # (scanners, typos) shares one label so it cannot create new series
            template = route_template(scope)
            method = scope["method"]
            http_requests.labels(method, template, str(status)).inc()
            http_request_seconds.labels(method, template).observe(
                time.perf_counter() - started
            )
