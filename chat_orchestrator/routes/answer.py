import time
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from chat_orchestrator.agent import AnswerAgent
from chat_orchestrator.auth import Caller, require_caller
from chat_orchestrator.clients import DmmError, DmmTimeout, GatewayClient, GatewayError
from chat_orchestrator.clients.dmm import dataset_name
from chat_orchestrator.era5land import (
    era5land_ap,
    era5land_connection,
    explore_succeeded,
    user_node_id,
)
from chat_orchestrator.errors import ErrorCode, ServiceError, Visibility, error_object
from chat_orchestrator.grants import ANSWER_GRANTS, denied_datasets
from chat_orchestrator.in_data_explore import (
    InDataExplore,
    from_execution,
    from_idd,
    with_errors,
)
from chat_orchestrator.logging_setup import logger
from chat_orchestrator.schemas import AnswerRequest, ErrorInfo

# In-dataset discovery, as DMM names it in ``causes``; its error code for a question
# its weather pipeline cannot ground in the data
IDD_SOURCE = "in-dataset-discovery"
IDD_UNANSWERABLE = "QUESTION_UNANSWERABLE"
CROISSANT = "croissant"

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
    request: Request,
    body: AnswerRequest,
    dataset_id: UUID,
    profile: dict[str, Any],
    connection: str,
    caller: Caller,
) -> InDataExplore:
    """In-dataset discovery's answer, as an AP through DMM, for a question on ERA5-Land
    alone (``connection``: the id of its database connection)."""
    settings = request.app.state.settings
    dmm = request.app.state.dmm

    ap = era5land_ap(body.question, str(dataset_id), connection, user_node_id(caller.claims))
    started = time.perf_counter()
    try:
        content = await dmm.explore_in_dataset(ap, caller.token, timeout=settings.era5land_timeout)
        result = content["metadata"]
    except DmmTimeout as exc:
        raise ServiceError(
            504,
            ErrorCode.ANSWER_TIMEOUT,
            "The answer took too long. Try a narrower question.",
            visibility=Visibility.USER,
            causes=exc.causes,
        ) from exc
    except DmmError as exc:
        logger.warning(
            "In-dataset discovery through DMM failed", error=str(exc), status=exc.status_code
        )
        if exc.cause_code(IDD_SOURCE) == IDD_UNANSWERABLE:
            # Shown as the Gateway shows a query IDD ran without result: a failed entry
            cause = next(c for c in exc.causes if c.get("source") == IDD_SOURCE)
            content = {}
            result = {"sql_results": {"status": "error", "message": cause.get("message")}}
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
    if content.get("query_error"):
        # IDD answered, but DMM could not run the query again to store it: the answer
        # is IDD's, and DMM stored no AP
        logger.warning("DMM did not store the in-dataset discovery result")
    logger.info(
        "Answered by in-dataset discovery through DMM",
        dataset=str(dataset_id),
        answered=explore_succeeded(result),
        idd_message=result.get("message"),
        stored=not content.get("query_error") and bool(content),
        latency_ms=round((time.perf_counter() - started) * 1000),
    )
    return from_idd(result, body.question, dataset_name(profile) or str(dataset_id))


def _error(description: str) -> dict:
    return {"model": ErrorInfo, "description": description}


@router.post(
    "/answer",
    response_model=InDataExplore,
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
) -> InDataExplore:
    """
    Answer the user's question from the datasets selected for it.

    The response is the Gateway's `InDataExplore` model, the one
    `POST /api/search/in-data-explore` returns from in-dataset discovery, so the
    Gateway can return it as it comes. `entries` holds the answer:

    - **ERA5-Land alone** (its profile names the ERA5-Land database): the question goes
      to in-dataset discovery's weather agent. One entry: the SQL it ran in
      `process.sql.query`, its rows as a `table` result (`kind` 1), and the
      coordinates it used in `data.InputParams`. A question it cannot answer is a
      failed entry (`status` 1) with a `message`.
    - **Any other selection**: an LLM answers step by step with two tools, `text_qa`
      (searches cross-dataset discovery in one dataset and answers from the passages
      found) and `tabular_qa` (read-only SQL over the tables of one dataset). One
      entry with a `markdown` result (`kind` 2): the answer, in Markdown without raw
      HTML.

    `steps` says how the answer was found, one step per action: the plan, each tool
    call with its input and output (or error), and the answer. An ERA5-Land answer has
    one step, the call to in-dataset discovery. Error responses have no steps.

    A dataset is used only when the caller holds `dg_ds-search` or
    `dg_ds-power-search` on it (callers with `dg_admin` or `dg_system` are not
    checked). Its profile is then read from DMM with the caller's token. A dataset
    that cannot be used or read is a failed entry with a `message` and its `error` in
    the common error format, and the answer uses the others. That is not a failure:
    the response is still 200, with `status` 0 while one entry succeeded.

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
    explore = None
    known: dict[UUID, dict[str, Any]] = {}
    settings = request.app.state.settings
    if len(allowed) == 1 and settings.era5land_database:
        # One dataset: is it ERA5-Land? Its profile, read here, is given to the agent
        # when the agent reads the same format, so DMM is asked once
        try:
            profile = await request.app.state.dmm.get_dataset(
                str(allowed[0]), caller.token, profile_format=CROISSANT
            )
        except DmmError:
            profile = None  # the agent reads it again and reports why it failed
        if profile is not None:
            connection = era5land_connection(profile, settings.era5land_database)
            if connection is not None:
                explore = await _era5land_answer(
                    request, body, allowed[0], profile, connection, caller
                )
            elif (settings.dmm_profile_format or "").lower() == CROISSANT:
                known[allowed[0]] = profile
    if explore is None:
        run = await agent.run(
            body.model_copy(update={"dataset_ids": allowed}), caller.token, profiles=known
        )
        explore = from_execution(body.question, run.response.execution, run.steps)
    return with_errors(explore, [_not_allowed(d) for d in denied])
