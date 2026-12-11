import hmac
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import (
    CORSMiddleware,
)
from fastapi.responses import JSONResponse, Response
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.src.core import metrics
from backend.src.core.body_limit import BodySizeLimit
from backend.src.core.config import settings
from backend.src.core.database import migrate_database, dispose
from backend.src.core.dependencies import SessionDep
from backend.src.core.origins import origins
from backend.src.exceptions.core import ExceptionCustom, Responses
from backend.src.exceptions.handlers import (
    custom_exceptions_handler,
    database_exceptions_handler,
    generic_exceptions_handler,
    starlette_exceptions_handlers,
    validation_exceptions_handler,
)
from backend.src.routes import (
    auth,
    dev_tools,
    document,
    interaction,
    llm_response,
    note,
    study_activity,
    study_progress,
    user,
)

# Uvicorn only configures its own loggers, so without this every logger.info() of the app
# is dropped. Limited to the "backend" loggers: turning on INFO for the root logger would
# also print the HTTP clients' request URLs.
_app_logger = logging.getLogger("backend")
_app_logger.setLevel(logging.INFO)
if not _app_logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter("%(levelname)s:     %(name)s - %(message)s")
    )
    _app_logger.addHandler(_handler)

logger = logging.getLogger(__name__)

# ----- Setting up app ----- #


@asynccontextmanager
async def lifespan(app: FastAPI):
    await migrate_database()

    yield

    await dispose()


app = FastAPI(
    lifespan=lifespan,
    responses={
        400: Responses.RESPONSE_400_BAD_REQUEST,
        500: Responses.RESPONSE_500_INTERNAL_SERVER_ERROR,
    },
)

# ----- Request size ----- #

# Added before CORS, so that CORS wraps it and the browser can read the refusal
app.add_middleware(BodySizeLimit)

# ----- CORS ----- #

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    max_age=600,
)

# Added last, so it is the outermost: it counts the answers of every other layer
# (413 from the size limit included)
app.add_middleware(metrics.MetricsMiddleware)

# ----- Exception handling ----- #

app.add_exception_handler(RequestValidationError, validation_exceptions_handler)  # type: ignore
app.add_exception_handler(StarletteHTTPException, starlette_exceptions_handlers)  # type: ignore
app.add_exception_handler(ExceptionCustom, custom_exceptions_handler)  # type: ignore
app.add_exception_handler(DBAPIError, database_exceptions_handler)  # type: ignore
app.add_exception_handler(Exception, generic_exceptions_handler)

# ----- Health check ----- #


@app.api_route("/ping", methods=["GET", "HEAD"], include_in_schema=False)
async def ping():
    """
    Target of the external keep-alive cron job. It must not touch the database:
    a query every few minutes would stop the database from ever suspending.
    """
    return {"status": "ok"}


# A good answer is reused for this long, so that calling /health in a loop cannot keep
# the database busy
HEALTH_CACHE_SECONDS = 30
_healthy_until = 0.0


@app.get("/health", include_in_schema=False)
async def health(session: SessionDep):
    """
    Liveness + database check for the container HEALTHCHECK and the hosting
    platform. Returns 503 (not 500) when the database cannot be reached.
    """
    global _healthy_until
    if time.monotonic() < _healthy_until:
        return {"status": "ok"}

    try:
        await session.execute(text("SELECT 1"))
    except Exception:
        logger.warning("Health check failed: database unreachable", exc_info=True)
        return JSONResponse(status_code=503, content={"status": "unavailable"})

    _healthy_until = time.monotonic() + HEALTH_CACHE_SECONDS
    return {"status": "ok"}


@app.get("/metrics", include_in_schema=False)
async def prometheus_metrics(request: Request):
    """
    For Prometheus. Does not exist unless METRICS_TOKEN is set, and then needs
    `Authorization: Bearer <token>`: the numbers show traffic and the models in use.
    """
    token = settings.METRICS_TOKEN
    if not token:
        return JSONResponse(status_code=404, content={"message": "Not Found"})
    scheme, _, given = request.headers.get("authorization", "").partition(" ")
    if scheme != "Bearer" or not hmac.compare_digest(given.encode(), token.encode()):
        return JSONResponse(status_code=401, content={"message": "Unauthorized"})
    return Response(metrics.render(), media_type="text/plain; version=0.0.4")


# ----- Mounting routers ----- #

app.include_router(
    auth.router,
    prefix="/api",
    tags=["auth"],
)

app.include_router(
    document.router,
    prefix="/api/document",
    tags=["document"],
)

app.include_router(
    interaction.router,
    prefix="/api/interaction",
    tags=["interaction"],
)

app.include_router(
    llm_response.router,
    prefix="/api/llm-response",
    tags=["llm-response"],
)

app.include_router(
    note.router,
    prefix="/api/note",
    tags=["note"],
)

app.include_router(
    user.router,
    prefix="/api/user",
    tags=["user"],
)

app.include_router(
    study_activity.router,
    prefix="/api/study-activity",
    tags=["study-activity"],
)

app.include_router(
    study_progress.router,
    prefix="/api/study-progress",
    tags=["study-progress"],
)

if settings.DEV_MODE:
    app.include_router(
        dev_tools.router,
        prefix="/api/dev",
        tags=["dev"],
    )
