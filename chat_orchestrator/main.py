import re
import time
import uuid
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response

from chat_orchestrator import APP_VERSION, __version__
from chat_orchestrator.agent import AnswerAgent, ChatModel
from chat_orchestrator.agent.tools import default_tools
from chat_orchestrator.auth import TokenVerifier
from chat_orchestrator.clients import CddClient, DmmClient, GatewayClient, IddClient
from chat_orchestrator.config import Settings, get_settings
from chat_orchestrator.errors import install_error_handlers, internal_error_response
from chat_orchestrator.llm import ScayleClient
from chat_orchestrator.logging_setup import logger, setup_logging
from chat_orchestrator.qa import DatabaseAccess, TableStore, TabularQA, TextQA
from chat_orchestrator.qa.text_qa import PassageSearch
from chat_orchestrator.routes import answer, health

# Header the Gateway API uses to correlate a request across DataGEMS services
CORRELATION_HEADER = "x-tracking-correlation"
_VALID_CORRELATION_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
# Probe endpoints are hit every minute; keep them out of the access log
_QUIET_PATHS = {"/", "/monitoring/ready"}

DESCRIPTION = """
Answers a user's question from the datasets selected for it. The response is an
`execution` section with typed outputs (a **Markdown** answer and the datasets used),
and errors use the DataGEMS common error format.

**Status:** prototype. An LLM agent answers with two tools: `text_qa` (searches
cross-dataset discovery in one dataset for its question, and answers from the passages
found) and `tabular_qa` (read-only DuckDB SQL over the tables of one dataset: its files
or its database).
"""


async def correlation_and_access_log(request: Request, call_next) -> Response:
    correlation_id = request.headers.get(CORRELATION_HEADER, "")
    if not _VALID_CORRELATION_ID.match(correlation_id):
        correlation_id = str(uuid.uuid4())
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(DGCorrelationId=correlation_id)

    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        # Unexpected: details stay in the logs, the caller gets the common format
        logger.exception("Unhandled error", method=request.method, path=request.url.path)
        response = internal_error_response()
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
    passage_search: PassageSearch | None = None,
    table_store: TableStore | None = None,
    gateway: GatewayClient | None = None,
    idd: IddClient | None = None,
) -> FastAPI:
    """The service. The clients default to the real ones built from ``settings``; tests
    and local runs pass stand-ins (a model, profiles, passage search, table store,
    dataset grants, in-dataset discovery)."""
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
    if passage_search is None:
        passage_search = CddClient(
            base_url=settings.cdd_base_url,
            verify_ssl=settings.cdd_verify_ssl,
            timeout=settings.cdd_timeout,
            search_mode=settings.cdd_search_mode,
        )
    if gateway is None:
        gateway = GatewayClient(
            base_url=settings.gateway_api_url,
            verify_ssl=settings.gateway_verify_ssl,
            timeout=settings.gateway_timeout,
        )
    if idd is None and settings.idd_base_url:
        idd = IddClient(
            base_url=settings.idd_base_url,
            verify_ssl=settings.idd_verify_ssl,
            timeout=settings.idd_timeout,
        )
    if table_store is None:
        table_store = TableStore(
            settings.data_root,
            settings.table_work_dir,
            settings.max_table_file_mb,
            databases=DatabaseAccess(
                user=settings.database_user,
                password=settings.database_password,
                extension_dir=settings.duckdb_extension_dir,
            ),
        )
    tools = default_tools(
        TextQA(
            llm,
            settings.agent_model,
            passage_search,
            top_k=settings.cdd_top_k,
            max_tokens=settings.agent_max_tokens,
        ),
        TabularQA(
            llm,
            settings.agent_model,
            table_store,
            max_tokens=settings.agent_max_tokens,
            thinking=settings.tabular_qa_thinking,
        ),
    )
    agent = AnswerAgent(
        llm,
        dmm,
        model=settings.agent_model,
        profile_format=settings.dmm_profile_format,
        tools=tools,
        max_steps=settings.agent_max_steps,
        time_budget=settings.agent_time_budget,
        max_tokens=settings.agent_max_tokens,
    )
    if settings.enable_auth and token_verifier is None and settings.oidc_issuer:
        token_verifier = TokenVerifier.from_settings(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        missing = settings.missing()
        if missing:
            # Fails the startup: a deployment without these must not serve requests
            raise RuntimeError(
                f"Missing settings: {', '.join(missing)} "
                "(ENABLE_AUTH=false drops OIDC_ISSUER and GATEWAY_API_URL, for local runs only)"
            )
        logger.info(
            "Starting Chat Orchestrator",
            version=APP_VERSION,
            root_path=settings.base_url,
            model=settings.agent_model,
            profiles=type(dmm).__name__,
            passages=type(passage_search).__name__,
            tables=type(table_store).__name__,
            era5land=type(idd).__name__ if idd is not None else "agent",
            data_root=settings.data_root,
            auth=settings.enable_auth,
        )
        if not settings.enable_auth:
            logger.warning(
                "ENABLE_AUTH is off: tokens and dataset grants are not checked. "
                "Use this for local runs only."
            )
        yield
        for client in (llm, dmm, passage_search, gateway, idd):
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
    app.state.passage_search = passage_search
    app.state.gateway = gateway
    app.state.idd = idd
    app.state.agent = agent
    app.state.token_verifier = token_verifier

    install_error_handlers(app)
    app.middleware("http")(correlation_and_access_log)
    app.include_router(answer.router)
    app.include_router(health.router)

    @app.get("/", tags=["Health"])
    async def read_root() -> dict:
        """Liveness probe."""
        return {"service": "dg-chat-orchestrator", "version": APP_VERSION}

    return app


app = create_app()
