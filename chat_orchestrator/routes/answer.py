import time
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from chat_orchestrator.agent import AnswerAgent
from chat_orchestrator.auth import Caller, require_caller
from chat_orchestrator.clients import (
    DmmError,
    GatewayClient,
    GatewayError,
    IddClient,
    IddError,
    IddTimeout,
)
from chat_orchestrator.clients.dmm import dataset_name
from chat_orchestrator.era5land import explore_markdown, explore_succeeded, is_era5land
from chat_orchestrator.errors import ErrorCode, ServiceError, Visibility, error_object
from chat_orchestrator.grants import ANSWER_GRANTS, denied_datasets
from chat_orchestrator.logging_setup import logger
from chat_orchestrator.schemas import (
    AnswerRequest,
    AnswerResponse,
    ErrorInfo,
    Execution,
    ExecutionStatus,
    MarkdownOutput,
)

# IDD's error code for a question its weather pipeline cannot ground in the data
IDD_UNANSWERABLE = "QUESTION_UNANSWERABLE"

router = APIRouter(prefix="/api/v1", tags=["Answer"])


def get_agent(request: Request) -> AnswerAgent:
    return request.app.state.agent


def get_gateway(request: Request) -> GatewayClient:
    return request.app.state.gateway


def _not_allowed(dataset_id) -> ErrorInfo:
    return ErrorInfo.model_validate(
        error_object(
            ErrorCode.DATASET_NOT_ALLOWED,
            "One of the selected datasets could not be used: you are not allowed to "
            "search its content.",
            visibility=Visibility.USER,
            context={"datasetId": str(dataset_id), "grants": sorted(ANSWER_GRANTS)},
        )
    )


async def _era5land_answer(
    request: Request, body: AnswerRequest, dataset_id: UUID, caller: Caller
) -> AnswerResponse | None:
    """IDD's answer when the only dataset is ERA5-Land; None sends the question to the
    agent (another dataset, IDD not configured, or a profile that cannot be read: the
    agent then reports it)."""
    idd: IddClient | None = request.app.state.idd
    if idd is None:
        return None
    settings = request.app.state.settings
    try:
        profile = await request.app.state.dmm.get_dataset(
            str(dataset_id), caller.token, profile_format="croissant"
        )
    except DmmError:
        return None
    if not is_era5land(profile, settings.era5land_database):
        return None

    name = dataset_name(profile) or "ERA5-Land"
    started = time.perf_counter()
    try:
        result = await idd.explore(body.question, caller.token)
    except IddTimeout as exc:
        raise ServiceError(
            504,
            ErrorCode.ANSWER_TIMEOUT,
            "The answer took too long. Try a narrower question.",
            visibility=Visibility.USER,
            causes=exc.causes,
        ) from exc
    except IddError as exc:
        logger.warning("In-dataset discovery failed", error=str(exc), status=exc.status_code)
        if exc.status_code == 400 and exc.code == IDD_UNANSWERABLE:
            result = {"status": "error"}
        elif exc.status_code == 401:
            raise ServiceError(
                401,
                ErrorCode.UNAUTHORIZED,
                "You need to sign in to ask questions.",
                visibility=Visibility.USER,
                causes=exc.causes,
            ) from exc
        else:
            raise ServiceError(
                424,
                ErrorCode.IDD_ERROR,
                "The weather data service could not answer the question.",
                causes=exc.causes,
            ) from exc
    logger.info(
        "Answered by in-dataset discovery",
        dataset=str(dataset_id),
        answered=explore_succeeded(result),
        idd_message=result.get("message"),
        latency_ms=round((time.perf_counter() - started) * 1000),
    )
    return AnswerResponse(
        conversation_id=body.conversation_id,
        execution=Execution(
            status=ExecutionStatus.COMPLETE,
            outputs=[MarkdownOutput(id="answer", data=explore_markdown(result, name))],
        ),
    )


def _error(description: str) -> dict:
    return {"model": ErrorInfo, "description": description}


@router.post(
    "/answer",
    response_model=AnswerResponse,
    response_model_exclude_none=True,
    summary="Answer a question from the selected datasets",
    responses={
        401: _error("Missing or invalid bearer token (`UNAUTHORIZED`)"),
        403: _error(
            "The caller does not have a required role (`FORBIDDEN`), or holds no search "
            "grant on any of the selected datasets (`NO_DATASET_ALLOWED`)"
        ),
        422: _error("Invalid request body (`VALIDATION_ERROR`)"),
        424: _error(
            "A service the answer needs failed: the dataset grants could not be read "
            "from the Gateway (`GATEWAY_ERROR`), none of the datasets could be read "
            "(`NO_DATASET_READABLE`), the language model could not be used "
            "(`LLM_UNAVAILABLE`) or in-dataset discovery failed on an ERA5-Land question "
            "(`IDD_ERROR`). `causes` holds the failed service's error."
        ),
        500: _error("Unexpected error (`INTERNAL_ERROR`)"),
        503: _error("The identity provider could not be reached (`IDENTITY_PROVIDER_UNAVAILABLE`)"),
        504: _error(
            "The answer took too long (`ANSWER_TIMEOUT`) or the language model did not "
            "answer in time (`LLM_TIMEOUT`)"
        ),
    },
)
async def answer_question(
    request: Request,
    body: AnswerRequest,
    agent: AnswerAgent = Depends(get_agent),
    gateway: GatewayClient = Depends(get_gateway),
    caller: Caller = Depends(require_caller),
) -> AnswerResponse:
    """
    Answer the user's question from the datasets selected for it.

    A dataset is used only when the caller holds `dg_ds-search` or
    `dg_ds-power-search` on it (callers with `dg_admin` or `dg_system` are not
    checked). Each dataset's profile is then read from DMM with the caller's token. A
    dataset that cannot be used or read is listed in `execution.errors`,
    `execution.status` is then `partial`, and the answer uses the others. That is not
    a failure: the response is still 200.

    `execution.outputs` holds a `markdown` output (id `answer`): the answer, in
    Markdown without raw HTML. When the datasets do not cover the question, it says
    what they do not cover.

    An LLM answers step by step with two tools: `text_qa` (searches cross-dataset
    discovery in one dataset and answers from the passages found) and `tabular_qa`
    (read-only SQL over the tables of one dataset).

    When the only dataset left is ERA5-Land (its profile names the ERA5-Land
    database), the question goes to in-dataset discovery's weather agent instead,
    and the answer is the rows it found and the SQL it ran. The response has the same
    shape.

    Errors use the DataGEMS common error format; the codes are listed in the docs.
    """
    try:
        denied = await denied_datasets(caller, body.dataset_ids, gateway)
    except GatewayError as exc:
        logger.error("Dataset grants not read", error=str(exc), status=exc.status_code)
        raise ServiceError(
            424,
            ErrorCode.GATEWAY_ERROR,
            "The permissions on the selected datasets could not be checked.",
            causes=exc.causes,
        ) from exc
    if denied:
        logger.warning(
            "Datasets without a search grant left out",
            datasets=[str(d) for d in denied],
            selected=len(body.dataset_ids),
        )
    if len(denied) == len(body.dataset_ids):
        raise ServiceError(
            403,
            ErrorCode.NO_DATASET_ALLOWED,
            "You are not allowed to search the content of the selected datasets.",
            visibility=Visibility.USER,
            context={"datasetIds": [str(d) for d in denied], "grants": sorted(ANSWER_GRANTS)},
        )

    allowed = [d for d in body.dataset_ids if d not in denied]
    response = None
    if len(allowed) == 1:
        response = await _era5land_answer(request, body, allowed[0], caller)
    if response is None:
        response = (
            await agent.run(body.model_copy(update={"dataset_ids": allowed}), caller.token)
        ).response
    if denied:
        execution = response.execution
        execution.errors = [_not_allowed(d) for d in denied] + execution.errors
        execution.status = ExecutionStatus.PARTIAL
    return response
