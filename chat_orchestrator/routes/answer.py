from fastapi import APIRouter, Depends, Request

from chat_orchestrator.agent import AnswerAgent
from chat_orchestrator.auth import Caller, require_caller
from chat_orchestrator.schemas import AnswerRequest, AnswerResponse

router = APIRouter(prefix="/api/v1", tags=["Answer"])


def get_agent(request: Request) -> AnswerAgent:
    return request.app.state.agent


@router.post(
    "/answer",
    response_model=AnswerResponse,
    summary="Answer a question from the datasets discovery found",
    responses={
        401: {"description": "Missing or invalid bearer token"},
        403: {"description": "The caller does not have a required role"},
        422: {"description": "Invalid request body"},
        503: {"description": "The identity provider could not be reached"},
    },
)
async def answer_question(
    body: AnswerRequest,
    agent: AnswerAgent = Depends(get_agent),
    caller: Caller = Depends(require_caller),
) -> AnswerResponse:
    """
    Answer the user's question from the datasets cross-dataset discovery found, and
    from the passages it returned, if any.

    Called after intent disambiguation has classified the input as a `question`.
    Each dataset's profile is read from DMM with the caller's token, so only datasets
    the caller may see are used; the others show up as failed `load_profile` steps.

    **For now the answer is a mock** (`mode: "mock"`): the profiles are loaded for
    real, the Markdown answer is canned.
    """
    return await agent.answer(body, caller.token)
