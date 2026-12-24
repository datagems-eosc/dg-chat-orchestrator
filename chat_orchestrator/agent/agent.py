import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from chat_orchestrator.agent.prompts import (
    EXECUTE_PROMPT,
    FINAL_ANSWER_PROMPT,
    PLAN_PROMPT,
    SYSTEM_PROMPT,
)
from chat_orchestrator.agent.tools import AgentContext, Tool, ToolResult, tool_spec
from chat_orchestrator.clients import DmmError
from chat_orchestrator.errors import (
    ErrorCode,
    ServiceError,
    Visibility,
    error_object,
    unreachable_cause,
)
from chat_orchestrator.llm import ChatModel, ScayleError, strip_thinking
from chat_orchestrator.logging_setup import logger
from chat_orchestrator.profiles import summarize_profile
from chat_orchestrator.schemas import (
    AnswerRequest,
    AnswerResponse,
    ErrorInfo,
    Execution,
    ExecutionStatus,
    MarkdownOutput,
)
from chat_orchestrator.steps import Step, ToolStep, answer_step, plan_step, tool_step

# Time kept back for the final answer when the budget runs out
FINAL_ANSWER_RESERVE = 20.0
SCAYLE_SOURCE = "scayle-llm"
LLM_FAILED = "The language model could not be used"


class ProfileSource(Protocol):
    async def get_dataset(
        self, dataset_id: str, token: str | None, *, profile_format: str | None = ...
    ) -> dict[str, Any]: ...


@dataclass
class AgentRun:
    """One answered request: the response, and the steps that produced it."""

    response: AnswerResponse
    steps: list[Step]


class AnswerAgent:
    """Answers a question from the datasets selected for it.

    It loads each dataset's profile first (from DMM). A dataset that cannot be read is
    reported in ``execution.errors`` and the answer uses the others; when none can be
    read, the request fails. Then the LLM answers: it first writes a plan from
    the dataset profiles (the ``plan`` step), then carries it out with the tools in
    ``tools.py`` step by step, seeing each result, and writes the final answer, within
    ``max_steps`` tool rounds and ``time_budget`` seconds. Past the budget, or when the
    LLM cannot be used, it raises a ``ServiceError``.
    """

    def __init__(
        self,
        llm: ChatModel,
        profiles: ProfileSource,
        *,
        model: str,
        profile_format: str | None = "croissant",
        tools: list[Tool] | None = None,
        max_steps: int = 8,
        time_budget: float = 180.0,
        max_tokens: int = 4096,
    ):
        self._llm = llm
        self._profiles = profiles
        self.model = model
        self._profile_format = profile_format
        self.tools = tools or []
        self._max_steps = max_steps
        self._time_budget = time_budget
        self._max_tokens = max_tokens

    async def answer(self, request: AnswerRequest, token: str | None) -> AnswerResponse:
        return (await self.run(request, token)).response

    async def run(
        self,
        request: AnswerRequest,
        token: str | None,
        steps: list[Step] | None = None,
        profiles: dict[UUID, dict[str, Any]] | None = None,
    ) -> AgentRun:
        """Answer the request. Pass ``steps`` to see them even when it fails, and
        ``profiles`` already read from DMM (in the agent's format) so they are not read
        again."""
        started = time.perf_counter()
        steps = [] if steps is None else steps
        try:
            async with asyncio.timeout(self._time_budget):
                response = await self._answer(request, token, steps, started, profiles or {})
        except TimeoutError as exc:
            steps.append(answer_step(len(steps) + 1, "Out of time", ok=False))
            raise ServiceError(
                504,
                ErrorCode.ANSWER_TIMEOUT,
                "The answer took too long. Try a narrower question.",
                visibility=Visibility.USER,
            ) from exc
        finally:
            logger.info(
                "Steps",
                steps=[
                    f"{step.tool if isinstance(step, ToolStep) else step.type}:{step.status}"
                    for step in steps
                ],
                latency_ms=_elapsed_ms(started),
            )
        return AgentRun(response=response, steps=steps)

    async def _answer(
        self,
        request: AnswerRequest,
        token: str | None,
        steps: list[Step],
        started: float,
        known: dict[UUID, dict[str, Any]],
    ) -> AnswerResponse:
        profiles, failures = await self._load_profiles(request.dataset_ids, token, known)
        if not profiles:
            raise ServiceError(
                424,
                ErrorCode.NO_DATASET_READABLE,
                "None of the selected datasets could be read. You may not have access to "
                "them, or they may no longer exist.",
                visibility=Visibility.USER,
                context={"datasetIds": [str(dataset_id) for dataset_id, _ in failures]},
                causes=[cause for _, exc in failures for cause in exc.causes],
            )
        context = AgentContext(
            question=request.question,
            dataset_ids=request.dataset_ids,
            profiles=profiles,
            token=token,
        )

        try:
            answer = await self._run_agent(context, steps, started)
        finally:
            # Nothing the request built is kept: its intermediate results (r1, r2 …)
            # and the DuckDB databases its tables were loaded into
            context.close()

        logger.info(
            "Answer produced",
            model=self.model,
            datasets=len(request.dataset_ids),
            profiles_loaded=len(profiles),
            tool_calls=sum(1 for s in steps if isinstance(s, ToolStep)),
            question_length=len(request.question),
            latency_ms=_elapsed_ms(started),
        )
        logger.debug("Question", question=request.question)
        errors = [ErrorInfo.model_validate(_dataset_error(d, exc)) for d, exc in failures]
        return AnswerResponse(
            conversation_id=request.conversation_id,
            execution=Execution(
                status=ExecutionStatus.PARTIAL if errors else ExecutionStatus.COMPLETE,
                outputs=[MarkdownOutput(id="answer", data=answer)],
                errors=errors,
            ),
        )

    # The agent loop

    async def _run_agent(self, context: AgentContext, steps: list[Step], started: float) -> str:
        tools = {tool.name: tool for tool in self.tools}
        specs = [tool_spec(tool) for tool in self.tools]
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT + self._describe_datasets(context)},
            {"role": "user", "content": context.question},
        ]
        deadline = started + self._time_budget

        # Plan first, from the dataset profiles, without tools
        try:
            message = await self._llm.complete(
                self.model,
                [
                    messages[0],
                    {"role": "user", "content": f"{context.question}\n\n{PLAN_PROMPT}"},
                ],
                temperature=0.0,
                max_tokens=self._max_tokens,
            )
        except ScayleError as exc:
            steps.append(plan_step(1, None, LLM_FAILED))
            raise self._llm_error(exc) from exc
        plan = strip_thinking(message.get("content"))
        steps.append(plan_step(1, plan, "The model wrote no plan"))
        if plan:
            logger.debug("Plan", plan=plan)
            messages += [
                {"role": "assistant", "content": f"Plan:\n{plan}"},
                {"role": "user", "content": EXECUTE_PROMPT},
            ]

        stopped = "Stopped at the step limit"
        for _ in range(self._max_steps):
            if time.perf_counter() > deadline - FINAL_ANSWER_RESERVE:
                stopped = "Stopped at the time limit"
                break
            try:
                message = await self._llm.complete(
                    self.model,
                    messages,
                    tools=specs,
                    tool_choice="auto",
                    temperature=0.0,
                    max_tokens=self._max_tokens,
                )
            except ScayleError as exc:
                steps.append(answer_step(len(steps) + 1, LLM_FAILED, ok=False))
                raise self._llm_error(exc) from exc

            tool_calls = message.get("tool_calls") or []
            content = strip_thinking(message.get("content"))
            if not tool_calls:
                if content:
                    steps.append(answer_step(len(steps) + 1, "Finished normally"))
                    return content
                stopped = "Asked again after an empty reply"
                break
            messages.append(
                {"role": "assistant", "content": content or None, "tool_calls": tool_calls}
            )
            for call in tool_calls:
                result = await self._call_tool(call, tools, context, steps, deadline)
                messages.append(
                    {"role": "tool", "tool_call_id": call.get("id", ""), "content": result.content}
                )

        # Out of steps or time, or the model answered with nothing: ask for the answer.
        try:
            message = await self._llm.complete(
                self.model,
                [*messages, {"role": "user", "content": FINAL_ANSWER_PROMPT}],
                temperature=0.0,
                max_tokens=self._max_tokens,
            )
        except ScayleError as exc:
            steps.append(answer_step(len(steps) + 1, LLM_FAILED, ok=False))
            raise self._llm_error(exc) from exc
        answer = strip_thinking(message.get("content"))
        if not answer:
            steps.append(answer_step(len(steps) + 1, "The model wrote no answer", ok=False))
            return "I could not complete an answer to this question."
        steps.append(answer_step(len(steps) + 1, stopped))
        return answer

    async def _call_tool(
        self,
        call: dict[str, Any],
        tools: dict[str, Tool],
        context: AgentContext,
        steps: list[Step],
        deadline: float,
    ) -> ToolResult:
        """Run one tool call and add its step."""
        started = time.perf_counter()
        function = call.get("function") or {}
        name = function.get("name") or "unknown"
        tool = tools.get(name)
        arguments = _parse_arguments(function.get("arguments"))
        if tool is None:
            message = f"There is no tool called {name!r}."
            result = ToolResult(ok=False, content=message, error=message)
        elif arguments is None:
            message = "The tool arguments are not a JSON object."
            result = ToolResult(ok=False, content=message, error=message)
        else:
            remaining = max(deadline - FINAL_ANSWER_RESERVE - time.perf_counter(), 1.0)
            try:
                result = await asyncio.wait_for(tool.run(arguments, context), timeout=remaining)
            except TimeoutError:
                message = "The tool ran out of time."
                result = ToolResult(ok=False, content=message, error=message)
            except ScayleError as exc:
                logger.warning("Tool could not reach the LLM", tool=name, error=str(exc))
                message = "The tool could not reach the language model."
                result = ToolResult(ok=False, content=message, error=message)
            except Exception as exc:
                logger.exception("Tool failed", tool=name)
                result = ToolResult(
                    ok=False,
                    content=f"The tool failed: {type(exc).__name__}.",
                    error="The tool failed.",
                )
        logger.info(
            "Tool called",
            tool=name,
            ok=result.ok,
            latency_ms=_elapsed_ms(started),
        )
        logger.debug("Tool arguments", tool=name, arguments=arguments)
        steps.append(
            tool_step(
                len(steps) + 1,
                name,
                arguments,
                context.profiles,
                output=result.output,
                summary=result.summary,
                error=None if result.ok else result.error,
            )
        )
        return result

    def _describe_datasets(self, context: AgentContext) -> str:
        return "\n\n".join(
            summarize_profile(dataset_id, profile)
            for dataset_id, profile in context.profiles.items()
        )

    def _llm_error(self, exc: ScayleError) -> ServiceError:
        """The error for an LLM call the answer cannot do without. SCAYLE is not a
        DataGEMS service, so its reply is never copied: the cause says what happened."""
        logger.warning(
            "LLM call failed", error=str(exc), status=exc.status_code, timed_out=exc.timed_out
        )
        if exc.timed_out:
            return ServiceError(
                504,
                ErrorCode.LLM_TIMEOUT,
                "The language model did not answer in time.",
                causes=[unreachable_cause(SCAYLE_SOURCE, "Language model request timed out.")],
            )
        if exc.status_code is not None:
            cause = unreachable_cause(
                SCAYLE_SOURCE,
                f"The language model answered HTTP {exc.status_code}.",
                status_code=exc.status_code,
            )
        elif exc.empty_reply:
            cause = unreachable_cause(
                SCAYLE_SOURCE, "The language model stopped before writing a reply."
            )
        else:
            cause = unreachable_cause(SCAYLE_SOURCE, "The language model could not be reached.")
        return ServiceError(
            424,
            ErrorCode.LLM_UNAVAILABLE,
            "The language model could not be used to answer the question.",
            causes=[cause],
        )

    # Profiles

    async def _load_profiles(
        self,
        dataset_ids: list[UUID],
        token: str | None,
        known: dict[UUID, dict[str, Any]] | None = None,
    ) -> tuple[dict[UUID, dict[str, Any]], list[tuple[UUID, DmmError]]]:
        """The profiles that could be read, and why the others could not; ``known``
        profiles are not read again."""
        known = known or {}

        async def load(dataset_id: UUID) -> dict[str, Any] | DmmError:
            if dataset_id in known:
                return known[dataset_id]
            try:
                return await self._profiles.get_dataset(
                    str(dataset_id), token, profile_format=self._profile_format
                )
            except DmmError as exc:
                logger.warning(
                    "Dataset profile not loaded",
                    dataset_id=str(dataset_id),
                    dmm_status=exc.status_code,
                    error=str(exc),
                )
                return exc

        results = await asyncio.gather(*(load(dataset_id) for dataset_id in dataset_ids))
        profiles: dict[UUID, dict[str, Any]] = {}
        failures: list[tuple[UUID, DmmError]] = []
        for dataset_id, outcome in zip(dataset_ids, results, strict=True):
            if isinstance(outcome, DmmError):
                failures.append((dataset_id, outcome))
            else:
                profiles[dataset_id] = outcome
        return profiles, failures


def _parse_arguments(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _dataset_error(dataset_id: UUID, exc: DmmError) -> dict[str, Any]:
    """The ``execution.errors`` entry for a selected dataset that could not be read."""
    if exc.status_code in (401, 403):
        code, message = (
            ErrorCode.DATASET_NOT_ALLOWED,
            "One of the selected datasets could not be used: you are not allowed to read it.",
        )
    elif exc.status_code == 404:
        code, message = (
            ErrorCode.DATASET_NOT_FOUND,
            "One of the selected datasets could not be used: it was not found.",
        )
    else:
        code, message = (
            ErrorCode.DATASET_NOT_READABLE,
            "One of the selected datasets could not be read right now.",
        )
    return error_object(
        code,
        message,
        visibility=Visibility.USER,
        context={"datasetId": str(dataset_id)},
        causes=exc.causes,
    )


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
