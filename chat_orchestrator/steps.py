"""The steps of an answer, as the response shows them (``steps``).

One step per action, in order: the plan, each tool call with its input and its output
(or error), and the final answer. Titles and summaries are written here from fixed
texts, never by the LLM. A question on ERA5-Land alone has one step: the call to
in-dataset discovery.

Steps leave the platform, so an ``error`` is one of this service's own texts (or a
message in-dataset discovery wrote for the user): raw exception text, hosts and paths
go to the logs only.
"""

import math
from datetime import date, datetime, time
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from chat_orchestrator.clients.dmm import dataset_name
from chat_orchestrator.qa.formatting import MAX_CELL_CHARS
from chat_orchestrator.qa.results import PREVIEW_ROWS, StoredResult

MAX_PLAN_CHARS = 4000
IDD_TOOL = "in_dataset_discovery"
INVALID_INPUT = "The tool could not run with this input."

# What a tool did, for the title: '<this> in "<dataset>"'
_ACTIONS = {"tabular_qa": "Queried tables", "text_qa": "Searched text"}

_CONFIG = ConfigDict(alias_generator=to_camel, serialize_by_alias=True, validate_by_name=True)


class StepStatus(StrEnum):
    OK = "ok"
    FAILED = "failed"


class _Step(BaseModel):
    model_config = _CONFIG

    step: int = Field(description="The step's number, from 1.")
    type: str
    status: StepStatus
    title: str = Field(description="What was done, in one line.")
    summary: str | None = Field(default=None, description="How it went, in one line.")


class PlanStep(_Step):
    """The plan the LLM wrote before using any tool."""

    type: Literal["plan"] = "plan"
    plan: str | None = Field(default=None, description="The plan, in Markdown.")


class TableOutput(BaseModel):
    """The result of a query."""

    model_config = _CONFIG

    result_name: str | None = Field(
        default=None, description="The name later steps use for this result in `inputs`."
    )
    sql: str | None = Field(default=None, description="The SQL that was run.")
    row_count: int = Field(description="All rows of the result.")
    columns: list[str]
    rows: list[list[Any]] | None = Field(
        default=None,
        description=f"The first {PREVIEW_ROWS} rows. Left out for in-dataset discovery, "
        "whose rows are all in `entries`.",
    )


class Passage(BaseModel):
    """A passage an answer cites."""

    model_config = _CONFIG

    number: int = Field(description="Its number in `answer`, e.g. 1 for `[1]`.")
    text: str = Field(description="The passage, as the LLM read it.")


class TextOutput(BaseModel):
    """An answer from the passages a search found."""

    model_config = _CONFIG

    found: bool = Field(description="Whether the passages contain the answer.")
    answer: str
    sources: list[Passage] = Field(
        default_factory=list, description="The passages the answer cites."
    )


class ToolStep(_Step):
    """A tool call: its input, and its output or error."""

    type: Literal["tool"] = "tool"
    tool: str = Field(description="`tabular_qa`, `text_qa` or `in_dataset_discovery`.")
    input: dict[str, Any] = Field(
        description="The tool's input, with the dataset's name instead of its id."
    )
    output: TableOutput | TextOutput | None = None
    error: str | None = Field(default=None, description="Failed steps only.")


class AnswerStep(_Step):
    """The final answer; `summary` says why the agent stopped. The text is in `entries`."""

    type: Literal["answer"] = "answer"


Step = Annotated[PlanStep | ToolStep | AnswerStep, Field(discriminator="type")]


def _shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


def _status(ok: bool) -> StepStatus:
    return StepStatus.OK if ok else StepStatus.FAILED


def rows_summary(count: int) -> str:
    return "1 row" if count == 1 else f"{count} rows"


def plan_step(number: int, plan: str | None, problem: str | None = None) -> PlanStep:
    return PlanStep(
        step=number,
        status=_status(bool(plan)),
        title="Planned the answer",
        summary=None if plan else problem,
        plan=_shorten(plan, MAX_PLAN_CHARS) if plan else None,
    )


def answer_step(number: int, summary: str, *, ok: bool = True) -> AnswerStep:
    return AnswerStep(step=number, status=_status(ok), title="Wrote the answer", summary=summary)


def tool_step(
    number: int,
    tool: str,
    arguments: dict[str, Any] | None,
    profiles: dict[UUID, dict[str, Any]],
    *,
    output: TableOutput | TextOutput | None = None,
    summary: str | None = None,
    error: str | None = None,
) -> ToolStep:
    """An agent's tool call; it failed when there is an ``error``."""
    shown = _named_input(arguments or {}, profiles)
    title = _ACTIONS.get(tool, "Called an unknown tool")
    if tool in _ACTIONS and shown.get("dataset"):
        title += f' in "{shown["dataset"]}"'
    return ToolStep(
        step=number,
        status=_status(error is None),
        title=title,
        summary=error or summary,
        tool=tool,
        input=shown,
        output=output if error is None else None,
        error=error,
    )


def idd_step(
    question: str,
    dataset: str,
    *,
    output: TableOutput | None = None,
    error: str | None = None,
) -> ToolStep:
    """The one step of a question on ERA5-Land alone."""
    if error is None and output is None:
        error = "The question could not be answered."
    return ToolStep(
        step=1,
        status=_status(error is None),
        title=f'Queried "{dataset}" with in-dataset discovery',
        summary=error or rows_summary(output.row_count),
        tool=IDD_TOOL,
        input={"question": question},
        output=output if error is None else None,
        error=error,
    )


def _named_input(arguments: dict[str, Any], profiles: dict[UUID, dict[str, Any]]) -> dict[str, Any]:
    """The arguments the LLM gave, with the dataset's name for its id, without the tables."""
    try:
        profile = profiles.get(UUID(str(arguments.get("dataset_id"))))
    except ValueError:
        profile = None
    shown: dict[str, Any] = {}
    for key, value in arguments.items():
        if key == "dataset_id":
            shown["dataset"] = (dataset_name(profile) if profile else None) or str(value)
        elif key != "tables":  # table ids; the SQL in the output names the tables
            shown[to_camel(key)] = value
    return shown


def table_output(result: StoredResult, sql: str | None) -> TableOutput:
    """A saved result: its size, and its first rows as JSON values."""
    rows = result.head.head(PREVIEW_ROWS).itertuples(index=False, name=None)
    return TableOutput(
        result_name=result.name,
        sql=sql,
        row_count=result.row_count,
        columns=[str(column) for column in result.head.columns],
        rows=[[json_value(value) for value in row] for row in rows],
    )


def json_value(value: Any) -> Any:
    """A table cell as a JSON value; long and nested values become short text."""
    if hasattr(value, "item") and not isinstance(value, (list, dict)):
        try:
            value = value.item()  # a NumPy scalar
        except ValueError:  # an array
            pass
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, (float, Decimal)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, (datetime, date, time)):
        # NaT is a datetime that is not equal to itself
        return value.isoformat() if value == value else None
    return _shorten(str(value), MAX_CELL_CHARS)
