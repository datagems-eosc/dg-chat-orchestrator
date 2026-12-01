import re
import time
import uuid
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response

from chat_orchestrator import __version__
from chat_orchestrator.agent import AnswerAgent, ChatModel
from chat_orchestrator.auth import TokenVerifier
from chat_orchestrator.clients import DmmClient
from chat_orchestrator.config import Settings, get_settings
from chat_orchestrator.llm import ScayleClient
from chat_orchestrator.logging_setup import logger, setup_logging
from chat_orchestrator.routes import answer, health

# Header the Gateway API uses to correlate a request across DataGEMS services
CORRELATION_HEADER = "x-tracking-correlation"
_VALID_CORRELATION_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
# Probe endpoints are hit every minute; keep them out of the access log
_QUIET_PATHS = {"/", "/monitoring/ready"}

DESCRIPTION = """
Answers a user's question from the datasets that cross-dataset discovery found, and
from the passages it returned, as a **Markdown** reply. Runs after intent
disambiguation has classified the input as a question.

**Status:** scaffold. Dataset profiles are read from DMM for real; the answer is a mock.
"""


async def correlation_and_access_log(request: Request, call_next) -> Response:
    correlation_id = request.headers.get(CORRELATION_HEADER, "")
    if not _VALID_CORRELATION_ID.match(correlation_id):
        correlation_id = str(uuid.uuid4())
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(DGCorrelationId=correlation_id)

    started = time.perf_counter()
    response = await call_next(request)
    response.headers[CORRELATION_HEADER] = correlation_id
    if request.url.path not in _QUIET_PATHS:
        logger.info(
            "Request handled",
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            latency_ms=round((time.perf_counter() - started) * 1000),
        )
    return response


def create_app(
    settings: Settings | None = None,
    llm: ChatModel | None = None,
    dmm: DmmClient | None = None,
    token_verifier: TokenVerifier | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(json_logs=settings.log_json, log_level=settings.log_level)

    if llm is None:
        llm = ScayleClient(
            base_url=settings.scayle_base_url,
            username=settings.scayle_username,
            password=settings.scayle_password,
            verify_ssl=settings.scayle_verify_ssl,
            timeout=settings.scayle_timeout,
        )
    if dmm is None:
        dmm = DmmClient(
            base_url=settings.dmm_base_url,
            verify_ssl=settings.dmm_verify_ssl,
            timeout=settings.dmm_timeout,
        )
    agent = AnswerAgent(
        llm,
        dmm,
        model=settings.agent_model,
        mode=settings.answer_mode,
        profile_format=settings.dmm_profile_format,
    )
    if settings.enable_auth and token_verifier is None:
        token_verifier = TokenVerifier.from_settings(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        logger.info(
            "Starting Chat Orchestrator",
            version=__version__,
            root_path=settings.base_url,
            mode=settings.answer_mode,
            model=settings.agent_model,
            dmm=settings.dmm_base_url,
            auth=settings.enable_auth,
        )
        yield
        for client in (llm, dmm):
            close = getattr(client, "aclose", None)
            if close is not None:
                await close()

    app = FastAPI(
        title="DataGEMS Chat Orchestrator",
        description=DESCRIPTION,
        version=__version__,
        root_path=settings.base_url,
        openapi_url="/openapi.json",
        docs_url="/swagger",
        redoc_url="/redoc",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.llm = llm
    app.state.dmm = dmm
    app.state.agent = agent
    app.state.token_verifier = token_verifier

    app.middleware("http")(correlation_and_access_log)
    app.include_router(answer.router)
    app.include_router(health.router)

    @app.get("/", tags=["Health"])
    async def read_root() -> dict:
        """Liveness probe."""
        return {"service": "dg-chat-orchestrator", "version": __version__}

    return app


app = create_app()
