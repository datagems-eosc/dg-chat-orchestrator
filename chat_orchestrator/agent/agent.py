import asyncio
import time
from typing import Any, Protocol
from uuid import UUID

from chat_orchestrator.agent.tools import AgentContext, Tool, default_tools
from chat_orchestrator.clients import DmmClient, DmmError
from chat_orchestrator.clients.dmm import dataset_name
from chat_orchestrator.logging_setup import logger
from chat_orchestrator.schemas import AgentStep, AnswerRequest, AnswerResponse, Source, StepStatus


class ChatModel(Protocol):
    async def complete(
        self, model: str, messages: list[dict[str, Any]], **kwargs: Any
    ) -> dict[str, Any]: ...

    async def list_models(self) -> list[str]: ...


class AnswerAgent:
    """Answers a question from the datasets (and passages) discovery found.

    Today (``mode="mock"``) it loads each dataset's profile from DMM for real, so
    the token forwarding and DMM access are exercised end to end, and returns a
    canned Markdown answer. The LLM-driven loop over the tools in ``tools.py``
    replaces the canned answer later; see docs/architecture.md.
    """

    def __init__(
        self,
        llm: ChatModel,
        dmm: DmmClient,
        *,
        model: str,
        mode: str = "mock",
        profile_format: str | None = "croissant",
        tools: list[Tool] | None = None,
    ):
        self._llm = llm
        self._dmm = dmm
        self.model = model
        self.mode = mode
        self._profile_format = profile_format
        self.tools = tools if tools is not None else default_tools()

    async def answer(self, request: AnswerRequest, token: str | None) -> AnswerResponse:
        started = time.perf_counter()
        steps: list[AgentStep] = []
        profiles = await self._load_profiles(request.dataset_ids, token, steps)
        context = AgentContext(
            question=request.question,
            dataset_ids=request.dataset_ids,
            chunks=request.chunks,
            profiles=profiles,
            token=token,
        )

        answer = render_mock_answer(context)
        steps.append(
            AgentStep(
                action="final_answer",
                status=StepStatus.OK,
                detail="Mock answer; the answer agent is not implemented yet.",
                latency_ms=0,
            )
        )
        sources = [
            Source(dataset_id=dataset_id, name=dataset_name(profile))
            for dataset_id, profile in profiles.items()
        ]
        logger.info(
            "Answer produced",
            mode=self.mode,
            datasets=len(request.dataset_ids),
            profiles_loaded=len(profiles),
            chunks=len(request.chunks),
            question_length=len(request.question),
            latency_ms=_elapsed_ms(started),
        )
        logger.debug("Question", question=request.question)
        return AnswerResponse(
            answer=answer, sources=sources, steps=steps, mode=self.mode, model=None
        )

    async def _load_profiles(
        self, dataset_ids: list[UUID], token: str | None, steps: list[AgentStep]
    ) -> dict[UUID, dict[str, Any]]:
        async def load(dataset_id: UUID) -> tuple[dict[str, Any] | None, AgentStep]:
            started = time.perf_counter()
            try:
                profile = await self._dmm.get_dataset(
                    str(dataset_id), token, profile_format=self._profile_format
                )
            except DmmError as exc:
                logger.warning(
                    "Dataset profile not loaded",
                    dataset_id=str(dataset_id),
                    dmm_status=exc.status_code,
                    error=str(exc),
                )
                return None, AgentStep(
                    action="load_profile",
                    status=StepStatus.FAILED,
                    dataset_id=dataset_id,
                    detail=_profile_failure(exc),
                    latency_ms=_elapsed_ms(started),
                )
            return profile, AgentStep(
                action="load_profile",
                status=StepStatus.OK,
                dataset_id=dataset_id,
                latency_ms=_elapsed_ms(started),
            )

        results = await asyncio.gather(*(load(dataset_id) for dataset_id in dataset_ids))
        profiles: dict[UUID, dict[str, Any]] = {}
        for dataset_id, (profile, step) in zip(dataset_ids, results, strict=True):
            steps.append(step)
            if profile is not None:
                profiles[dataset_id] = profile
        return profiles


def _profile_failure(exc: DmmError) -> str:
    if exc.status_code in (401, 403):
        return "Not allowed to read this dataset."
    if exc.status_code == 404:
        return "Dataset not found."
    return "The dataset's profile could not be loaded."


def render_mock_answer(context: AgentContext) -> str:
    lines = [
        "**Mock answer.** The chat orchestrator does not compute answers yet.",
        "",
        f"> {context.question}",
        "",
    ]
    if context.profiles:
        lines.append("It would answer from these datasets:")
        lines.append("")
        for dataset_id, profile in context.profiles.items():
            lines.append(f"- {dataset_name(profile) or 'Unnamed dataset'} (`{dataset_id}`)")
    else:
        lines.append("None of the datasets' profiles could be loaded.")
    if context.chunks:
        lines += ["", f"It received {len(context.chunks)} passage(s) from dataset discovery."]
    return "\n".join(lines)


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
