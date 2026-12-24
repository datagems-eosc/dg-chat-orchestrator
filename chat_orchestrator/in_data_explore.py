"""The response of ``POST /api/v1/answer``: the Gateway's ``InDataExplore`` model.

The Gateway's ``POST /api/search/in-data-explore`` calls in-dataset discovery's
``GET /explore`` and turns its answer into ``InDataExplore`` (dg-app-api,
``Model/InDataExplore.cs`` and ``Model/Builder/InDataExplorationBuilder.cs``), which
the UI reads (dg-app-ui, ``lib/answerParts/readAnswer.ts``). This service answers in
that same model, so the Gateway can call it in place of ``/explore`` and return the
result as it comes:

- an answer from in-dataset discovery (ERA5-Land alone) is built as the Gateway builds
  it: one entry, its SQL in ``process.sql`` and its rows as a ``table`` result;
- an answer from the agent is one entry with a ``markdown`` result (``kind`` 2, which
  the UI reads; the Gateway model needs that result type added);
- a selected dataset that could not be used is a failed entry (``status`` 1) with a
  ``message`` and the error in the common format (``error``);
- ``steps`` says how the answer was found (``steps.py``); the Gateway model needs that
  field added.

JSON names and enum numbers are the Gateway's. Fields without a value are left out, as
the Gateway does.
"""

from enum import IntEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from chat_orchestrator.schemas import ErrorInfo, Execution
from chat_orchestrator.steps import Step, TableOutput, idd_step

_CONFIG = ConfigDict(serialize_by_alias=True, validate_by_name=True)


class Status(IntEnum):
    SUCCESS = 0
    ERROR = 1


class ProcessKind(IntEnum):
    NONE = 0
    SQL = 1


class ResultKind(IntEnum):
    NONE = 0
    TABLE = 1
    MARKDOWN = 2


# The Gateway's names for each enum's numbers (the enums share the numbers 0 to 2)
_NAMES: dict[type, dict[int, str]] = {
    Status: {Status.SUCCESS: "Success", Status.ERROR: "Error"},
    ProcessKind: {ProcessKind.NONE: "None", ProcessKind.SQL: "Sql"},
    ResultKind: {
        ResultKind.NONE: "None",
        ResultKind.TABLE: "Table",
        ResultKind.MARKDOWN: "Markdown",
    },
}


def _name(value: IntEnum) -> str:
    return _NAMES[type(value)][value]


class SqlGeneration(BaseModel):
    model_config = _CONFIG

    reasoning: str | None = None
    pattern: str | None = None
    query: str | None = Field(default=None, description="The SQL that was run.")


class Process(BaseModel):
    """How the result was found: ``kind`` 1 (``Sql``) with the SQL, or 0 (``None``)."""

    model_config = _CONFIG

    kind: ProcessKind
    kind_name: str = Field(alias="kindName")
    sql: SqlGeneration | None = None


class Column(BaseModel):
    model_config = _CONFIG

    column_number: int = Field(alias="columnNumber")
    name: str


class Cell(BaseModel):
    model_config = _CONFIG

    column: str
    value: Any = None


class Row(BaseModel):
    model_config = _CONFIG

    row_number: int = Field(alias="rowNumber")
    cells: list[Cell]


class Table(BaseModel):
    model_config = _CONFIG

    columns: list[Column]
    rows: list[Row]


class Result(BaseModel):
    """``kind`` 1 (``Table``) with ``table``, 2 (``Markdown``) with ``markdown``, or 0
    (``None``) with only a ``message``."""

    model_config = _CONFIG

    kind: ResultKind
    kind_name: str = Field(alias="kindName")
    message: str | None = None
    table: Table | None = None
    markdown: str | None = Field(default=None, description="Markdown without raw HTML.")


class Entry(BaseModel):
    model_config = _CONFIG

    process: Process
    result: Result
    status: Status
    status_name: str = Field(alias="statusName")
    error: ErrorInfo | None = Field(
        default=None,
        description="Failed entries only: why, in the common error format. Not in the "
        "Gateway's model.",
    )


class InDataExplore(BaseModel):
    model_config = ConfigDict(
        **_CONFIG,
        json_schema_extra={
            "examples": [
                {
                    "question": "What was the average mean temperature in Zurich in 2020?",
                    "data": {"InputParams": None},
                    "status": 0,
                    "statusName": "Success",
                    "entries": [
                        {
                            "process": {
                                "kind": 1,
                                "kindName": "Sql",
                                "sql": {"query": "SELECT AVG(tmean) - 273.15 AS ..."},
                            },
                            "result": {
                                "kind": 1,
                                "kindName": "Table",
                                "table": {
                                    "columns": [{"columnNumber": 0, "name": "avg_tmean_celsius"}],
                                    "rows": [
                                        {
                                            "rowNumber": 0,
                                            "cells": [
                                                {"column": "avg_tmean_celsius", "value": 10.44}
                                            ],
                                        }
                                    ],
                                },
                            },
                            "status": 0,
                            "statusName": "Success",
                        }
                    ],
                },
                {
                    "question": "Which station recorded the highest temperature in 2017?",
                    "status": 0,
                    "statusName": "Success",
                    "entries": [
                        {
                            "process": {"kind": 0, "kindName": "None"},
                            "result": {
                                "kind": 2,
                                "kindName": "Markdown",
                                "markdown": "### Highest temperature in 2017\n\n...",
                            },
                            "status": 0,
                            "statusName": "Success",
                        }
                    ],
                    "steps": [
                        {
                            "step": 1,
                            "type": "plan",
                            "status": "ok",
                            "title": "Planned the answer",
                            "plan": "1. tabular_qa on daily.csv: ...",
                        },
                        {
                            "step": 2,
                            "type": "tool",
                            "status": "ok",
                            "title": 'Queried tables in "Weather stations"',
                            "summary": "1 row",
                            "tool": "tabular_qa",
                            "input": {
                                "question": "Which station had the highest t_max in 2017?",
                                "dataset": "Weather stations",
                            },
                            "output": {
                                "resultName": "r1",
                                "sql": "SELECT station, t_max FROM ...",
                                "rowCount": 1,
                                "columns": ["station", "t_max"],
                                "rows": [["ST3", 36.5]],
                            },
                        },
                        {
                            "step": 3,
                            "type": "answer",
                            "status": "ok",
                            "title": "Wrote the answer",
                            "summary": "Finished normally",
                        },
                    ],
                },
            ]
        },
    )

    question: str
    data: dict[str, Any] | None = Field(
        default=None,
        description="`InputParams`: the coordinates in-dataset discovery used, as it "
        "returned them (ERA5-Land answers only).",
    )
    status: Status = Field(description="0 when at least one entry succeeded, else 1.")
    status_name: str = Field(alias="statusName")
    entries: list[Entry]
    steps: list[Step] = Field(
        default_factory=list,
        description="How the answer was found, in order: the plan, each tool call with its "
        "input and output, and the answer. ERA5-Land answers have one step, the call to "
        "in-dataset discovery. Not in the Gateway's model.",
    )


def _process(kind: ProcessKind, sql: SqlGeneration | None = None) -> Process:
    return Process(kind=kind, kind_name=_name(kind), sql=sql)


def _result(kind: ResultKind, **fields: Any) -> Result:
    return Result(kind=kind, kind_name=_name(kind), **fields)


def _entry(status: Status, process: Process, result: Result, **fields: Any) -> Entry:
    return Entry(status=status, status_name=_name(status), process=process, result=result, **fields)


def _explore(
    question: str,
    entries: list[Entry],
    data: dict[str, Any] | None = None,
    steps: list[Step] | None = None,
) -> InDataExplore:
    ok = any(entry.status == Status.SUCCESS for entry in entries)
    status = Status.SUCCESS if ok else Status.ERROR
    return InDataExplore(
        question=question,
        data=data,
        status=status,
        status_name=_name(status),
        entries=entries,
        steps=steps or [],
    )


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def from_idd(result: dict[str, Any], question: str, dataset: str) -> InDataExplore:
    """In-dataset discovery's ``/explore`` answer, built as the Gateway builds it, with
    its one step; ``dataset`` is the dataset's name."""
    sql_results = result.get("sql_results") if isinstance(result.get("sql_results"), dict) else {}
    message = _text(sql_results.get("message"))
    succeeded = str(sql_results.get("status") or "").lower() == "success"
    status = Status.SUCCESS if succeeded else Status.ERROR

    sql = SqlGeneration(
        reasoning=_text(result.get("reasoning")),
        pattern=_text(result.get("sql_pattern")),
        query=_text(result.get("sql_query")),
    )
    has_sql = sql.reasoning or sql.pattern or sql.query
    process = _process(ProcessKind.SQL, sql) if has_sql else _process(ProcessKind.NONE)

    data = sql_results.get("data")
    rows_in = [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []
    names: list[str] = []
    if not succeeded or not rows_in:
        outcome = _result(ResultKind.NONE, message=message)
    else:
        for row in rows_in:
            names.extend(str(key) for key in row if str(key) not in names)
        table = Table(
            columns=[Column(column_number=i, name=name) for i, name in enumerate(names)],
            rows=[
                Row(
                    row_number=i,
                    cells=[Cell(column=str(key), value=value) for key, value in row.items()],
                )
                for i, row in enumerate(rows_in)
            ],
        )
        outcome = _result(ResultKind.TABLE, message=message, table=table)

    if succeeded:
        found = TableOutput(sql=sql.query, row_count=len(rows_in), columns=names)
        step = idd_step(question, dataset, output=found)
    else:
        step = idd_step(question, dataset, error=message)
    return _explore(
        _text(result.get("question")) or question,
        [_entry(status, process, outcome)],
        data={"InputParams": result.get("input_params")},
        steps=[step],
    )


def from_execution(question: str, execution: Execution, steps: list[Step]) -> InDataExplore:
    """The agent's answer: a ``markdown`` entry, and a failed entry per dataset it could
    not read."""
    entries = [error_entry(error) for error in execution.errors]
    entries += [
        _entry(
            Status.SUCCESS,
            _process(ProcessKind.NONE),
            _result(ResultKind.MARKDOWN, markdown=output.data),
        )
        for output in execution.outputs
    ]
    return _explore(question, entries, steps=steps)


def error_entry(error: ErrorInfo) -> Entry:
    """A failed entry: a selected dataset that could not be used, or a question in-dataset
    discovery could not answer."""
    message = error.message if error.visibility == "user" else None
    return _entry(
        Status.ERROR,
        _process(ProcessKind.NONE),
        _result(ResultKind.NONE, message=message),
        error=error,
    )


def with_errors(explore: InDataExplore, errors: list[ErrorInfo]) -> InDataExplore:
    """The response with a failed entry per error first (datasets left out before)."""
    if not errors:
        return explore
    entries = [error_entry(error) for error in errors] + explore.entries
    return _explore(explore.question, entries, explore.data, explore.steps)
