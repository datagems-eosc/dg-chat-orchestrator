from fastapi import APIRouter, Depends, Request

from chat_orchestrator.agent import AnswerAgent
from chat_orchestrator.auth import Caller, require_caller
from chat_orchestrator.schemas import AnswerRequest, AnswerResponse, ErrorInfo

router = APIRouter(prefix="/api/v1", tags=["Answer"])


def get_agent(request: Request) -> AnswerAgent:
    return request.app.state.agent


def _error(description: str) -> dict:
    return {"model": ErrorInfo, "description": description}


@router.post(
    "/answer",
    response_model=AnswerResponse,
    response_model_exclude_none=True,
    summary="Answer a question from the selected datasets",
    responses={
        401: _error("Missing or invalid bearer token (`UNAUTHORIZED`)"),
        403: _error("The caller does not have a required role (`FORBIDDEN`)"),
        422: _error("Invalid request body (`VALIDATION_ERROR`)"),
        424: _error(
            "A service the answer needs failed: none of the datasets could be read "
            "(`NO_DATASET_READABLE`) or the language model could not be used "
            "(`LLM_UNAVAILABLE`). `causes` holds the failed service's error."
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
    body: AnswerRequest,
    agent: AnswerAgent = Depends(get_agent),
    caller: Caller = Depends(require_caller),
) -> AnswerResponse:
    """
    Answer the user's question from the datasets selected for it.

    Each dataset's profile is read from DMM with the caller's token, so only datasets
    the caller may see are used. A dataset that cannot be read is listed in
    `execution.errors`, `execution.status` is then `partial`, and the answer uses the
    others. That is not a failure: the response is still 200.

    `execution.outputs` holds a `markdown` output (id `answer`): the answer, in
    Markdown without raw HTML. When the datasets do not cover the question, it says
    what they do not cover.

    An LLM answers step by step with two tools: `text_qa` (searches cross-dataset
    discovery in one dataset and answers from the passages found) and `tabular_qa`
    (read-only SQL over the tables of one dataset).

    Errors use the DataGEMS common error format; the codes are listed in the docs.
    """
    return (await agent.run(body, caller.token)).response
