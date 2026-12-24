"""The agent loop with a scripted model: plan, tool calls, answer."""

import asyncio
from uuid import UUID

import pytest

from chat_orchestrator.agent import AnswerAgent
from chat_orchestrator.agent.prompts import FINAL_ANSWER_PROMPT, PLAN_PROMPT
from chat_orchestrator.agent.tools import AgentContext, TabularQATool, ToolResult
from chat_orchestrator.errors import ServiceError
from chat_orchestrator.llm import ScayleError
from chat_orchestrator.qa import TableStore, TabularQA
from chat_orchestrator.schemas import AnswerRequest, AnswerResponse
from chat_orchestrator.steps import TableOutput

from .conftest import (
    WEATHER,
    FakeDmm,
    ScriptedLLM,
    sql_reply,
    tool_call,
    weather_profile,
    write_weather_files,
)

pytestmark = pytest.mark.anyio

QUESTION = "Which station was the hottest?"
ANSWER = "**ST3** was the hottest, at 36.5 °C."


class RecordingTool:
    """A tool that records its calls and returns a fixed result."""

    name = "tabular_qa"
    description = "Answers over tables."
    parameters = {"type": "object", "properties": {}}

    def __init__(self):
        self.calls: list[dict] = []
        self.results_seen: list = []

    async def run(self, arguments: dict, context: AgentContext) -> ToolResult:
        self.calls.append(arguments)
        self.results_seen.append(context.results)
        return ToolResult(
            ok=True,
            content="Saved as r1: 1 row. | ST3 | 36.5 |",
            sources=((UUID(WEATHER), "file-daily"),),
            output=TableOutput(
                result_name="r1", sql="SELECT 1", row_count=1, columns=["t"], rows=[[36.5]]
            ),
            summary="1 row",
        )


def make_agent(
    llm, tool=None, profiles=None, max_steps: int = 4, time_budget: float = 180.0
) -> AnswerAgent:
    return AnswerAgent(
        llm,
        FakeDmm({WEATHER: weather_profile()} if profiles is None else profiles),
        model="m",
        tools=[tool or RecordingTool()],
        max_steps=max_steps,
        time_budget=time_budget,
    )


def request() -> AnswerRequest:
    return AnswerRequest.model_validate({"question": QUESTION, "datasetIds": [WEATHER]})


def answer_of(response: AnswerResponse) -> str:
    return response.execution.outputs[0].data


TOOL_ARGUMENTS = {"question": "hottest station", "dataset_id": WEATHER, "tables": ["file-daily"]}


async def test_plan_then_tools_then_the_answer():
    tool = RecordingTool()
    llm = ScriptedLLM(
        ["1. tabular_qa on daily.csv", tool_call("tabular_qa", TOOL_ARGUMENTS), ANSWER]
    )

    run = await make_agent(llm, tool).run(request(), token="t")

    assert answer_of(run.response) == ANSWER
    assert run.response.execution.status == "complete"
    plan, tool_step, answer = run.steps
    assert (plan.step, plan.type, plan.status) == (1, "plan", "ok")
    assert plan.plan == "1. tabular_qa on daily.csv"
    assert (tool_step.step, tool_step.type, tool_step.status) == (2, "tool", "ok")
    assert tool_step.title == 'Queried tables in "Weather stations"'
    assert (tool_step.tool, tool_step.summary) == ("tabular_qa", "1 row")
    assert tool_step.input == {"question": "hottest station", "dataset": "Weather stations"}
    assert tool_step.output.rows == [[36.5]]
    assert (answer.step, answer.type, answer.summary) == (3, "answer", "Finished normally")
    assert tool.calls == [TOOL_ARGUMENTS]


async def test_the_plan_call_offers_no_tools_and_the_rounds_do():
    llm = ScriptedLLM(["1. a plan", ANSWER])

    await make_agent(llm).answer(request(), token=None)

    plan_call, round_call = llm.calls
    assert "tools" not in plan_call
    assert plan_call["messages"][-1]["content"] == f"{QUESTION}\n\n{PLAN_PROMPT}"
    assert "Weather stations" in plan_call["messages"][0]["content"]  # the profile summary
    assert [t["function"]["name"] for t in round_call["tools"]] == ["tabular_qa"]
    assert round_call["messages"][2] == {"role": "assistant", "content": "Plan:\n1. a plan"}


async def test_the_tool_result_goes_back_to_the_model():
    llm = ScriptedLLM(["plan", tool_call("tabular_qa", TOOL_ARGUMENTS, "call_7"), ANSWER])

    await make_agent(llm).answer(request(), token=None)

    last = llm.calls[-1]["messages"][-1]
    assert last == {
        "role": "tool",
        "tool_call_id": "call_7",
        "content": "Saved as r1: 1 row. | ST3 | 36.5 |",
    }


async def test_the_answer_is_forced_at_the_round_limit():
    call = tool_call("tabular_qa", TOOL_ARGUMENTS)
    llm = ScriptedLLM(["plan", call, call, "Partial answer."])

    run = await make_agent(llm, max_steps=2).run(request(), token=None)

    assert answer_of(run.response) == "Partial answer."
    assert run.steps[-1].summary == "Stopped at the step limit"
    final_call = llm.calls[-1]
    assert "tools" not in final_call
    assert final_call["messages"][-1] == {"role": "user", "content": FINAL_ANSWER_PROMPT}


async def test_the_request_results_are_deleted_at_the_end():
    tool = RecordingTool()
    llm = ScriptedLLM(["plan", tool_call("tabular_qa", TOOL_ARGUMENTS), ANSWER])

    await make_agent(llm, tool).answer(request(), token=None)

    assert tool.results_seen[0].names == [] and tool.results_seen[0].path is None


@pytest.mark.parametrize("fails", [False, True], ids=["answered", "model fails after loading"])
async def test_the_tables_loaded_for_a_request_are_deleted_at_the_end(tmp_path, fails):
    data_root = tmp_path / "data"
    write_weather_files(data_root)
    data_before = sorted((p, p.stat().st_mtime_ns) for p in data_root.rglob("*"))
    work_dir = tmp_path / "tables"
    replies = ["plan", tool_call("tabular_qa", TOOL_ARGUMENTS), sql_reply("SELECT 1 AS n")]
    replies.append(ScayleError("down") if fails else ANSWER)
    llm = ScriptedLLM(replies)
    tool = TabularQATool(TabularQA(llm, "m", TableStore(data_root, work_dir)))

    if fails:
        with pytest.raises(ServiceError):
            await make_agent(llm, tool).run(request(), token=None)
    else:
        run = await make_agent(llm, tool).run(request(), token=None)
        assert (run.steps[1].tool, run.steps[1].status) == ("tabular_qa", "ok")

    assert list(work_dir.iterdir()) == []  # a folder was made for the request, then deleted
    assert sorted((p, p.stat().st_mtime_ns) for p in data_root.rglob("*")) == data_before


@pytest.mark.parametrize(
    ("call", "message"),
    [
        (tool_call("no_such_tool", {}), "There is no tool called 'no_such_tool'."),
        (
            {"tool_calls": [{"id": "c", "function": {"name": "tabular_qa", "arguments": "[1"}}]},
            "The tool arguments are not a JSON object.",
        ),
    ],
)
async def test_bad_tool_calls_become_failed_steps(call, message):
    llm = ScriptedLLM(["plan", call, ANSWER])

    run = await make_agent(llm).run(request(), token=None)

    failed = run.steps[1]
    assert failed.status == "failed" and failed.error == failed.summary == message
    assert llm.calls[-1]["messages"][-1]["content"] == message
    assert answer_of(run.response) == ANSWER


async def test_a_tool_that_raises_does_not_end_the_request():
    class BrokenTool(RecordingTool):
        async def run(self, arguments, context):
            raise RuntimeError("boom")

    llm = ScriptedLLM(["plan", tool_call("tabular_qa", TOOL_ARGUMENTS), ANSWER])

    run = await make_agent(llm, BrokenTool()).run(request(), token=None)

    assert run.steps[1].error == "The tool failed."
    assert run.steps[1].output is None
    assert answer_of(run.response) == ANSWER


@pytest.mark.parametrize(
    ("error", "status", "code", "cause"),
    [
        (ScayleError("down"), 424, "LLM_UNAVAILABLE", "The language model could not be reached."),
        (
            ScayleError("HTTP 500: secret", status_code=500),
            424,
            "LLM_UNAVAILABLE",
            "The language model answered HTTP 500.",
        ),
        (
            ScayleError("empty", empty_reply=True),
            424,
            "LLM_UNAVAILABLE",
            "The language model stopped before writing a reply.",
        ),
        (
            ScayleError("read timeout", timed_out=True),
            504,
            "LLM_TIMEOUT",
            "Language model request timed out.",
        ),
    ],
)
async def test_an_unusable_model_is_an_error(error, status, code, cause):
    llm = ScriptedLLM([error])
    steps: list = []

    with pytest.raises(ServiceError) as raised:
        await make_agent(llm).run(request(), token=None, steps=steps)

    body = raised.value.body()
    assert (raised.value.status_code, body["code"], body["visibility"]) == (status, code, "system")
    assert [c["source"] for c in body["causes"]] == ["scayle-llm"]
    assert body["causes"][0]["message"] == cause
    assert "secret" not in str(body)
    assert (steps[-1].type, steps[-1].status) == ("plan", "failed")
    assert steps[-1].summary == "The language model could not be used"


async def test_running_past_the_time_budget_is_an_answer_timeout():
    class SlowLLM(ScriptedLLM):
        async def complete(self, model, messages, **kwargs):
            await asyncio.sleep(5)
            return await super().complete(model, messages, **kwargs)

    llm = SlowLLM(["plan", ANSWER])

    with pytest.raises(ServiceError) as raised:
        await make_agent(llm, time_budget=0.3).run(request(), token=None)

    body = raised.value.body()
    assert (raised.value.status_code, body["code"], body["visibility"]) == (
        504,
        "ANSWER_TIMEOUT",
        "user",
    )


async def test_without_any_readable_dataset_the_request_fails_without_an_llm_call():
    llm = ScriptedLLM([])
    steps: list = []

    with pytest.raises(ServiceError) as raised:
        await make_agent(llm, profiles={}).run(request(), token=None, steps=steps)

    body = raised.value.body()
    assert (raised.value.status_code, body["code"], body["visibility"]) == (
        424,
        "NO_DATASET_READABLE",
        "user",
    )
    assert body["context"] == {"datasetIds": [WEATHER]}
    assert steps == []
    assert llm.calls == []


# The steps


async def test_two_calls_in_one_reply_are_two_steps():
    call = tool_call("tabular_qa", TOOL_ARGUMENTS)
    call["tool_calls"] += tool_call("tabular_qa", TOOL_ARGUMENTS, "call_2")["tool_calls"]
    llm = ScriptedLLM(["plan", call, ANSWER])

    run = await make_agent(llm).run(request(), token=None)

    assert [(s.step, s.type) for s in run.steps] == [
        (1, "plan"),
        (2, "tool"),
        (3, "tool"),
        (4, "answer"),
    ]


async def test_an_answer_at_the_time_limit_says_so():
    # The budget is below the time kept for the final answer: no tool round is made
    llm = ScriptedLLM(["plan", "From what I have."])

    run = await make_agent(llm, time_budget=5.0).run(request(), token=None)

    assert run.steps[-1].summary == "Stopped at the time limit"


@pytest.mark.parametrize(
    ("reply", "status", "summary"),
    [
        ("Here it is.", "ok", "Asked again after an empty reply"),
        ("", "failed", "The model wrote no answer"),
    ],
)
async def test_an_empty_reply(reply, status, summary):
    llm = ScriptedLLM(["plan", "", reply])

    run = await make_agent(llm).run(request(), token=None)

    assert (run.steps[-1].status, run.steps[-1].summary) == (status, summary)


async def test_no_plan_is_a_failed_step():
    run = await make_agent(ScriptedLLM(["", ANSWER])).run(request(), token=None)

    plan = run.steps[0]
    assert (plan.status, plan.plan, plan.summary) == ("failed", None, "The model wrote no plan")
