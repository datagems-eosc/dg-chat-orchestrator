"""The tools the answer agent calls.

The agent (see ``agent.py``) loops: it asks the LLM what to do next, runs the tool
the LLM picks, adds the result to the conversation, and stops when the LLM writes
the final answer or a limit is reached. Tools are offered to the LLM in the OpenAI
function-calling format, which SCAYLE's API accepts.

Every tabular_qa result is saved for the rest of the request as r1, r2 … (see
``chat_orchestrator.qa.results``); tabular_qa and text_qa take earlier results by
name in ``inputs``, so a large result is used in full instead of being copied by the LLM.
The tables tabular_qa opens belong to the request too (a ``TableSession``):
``AgentContext.close`` deletes them together with the results.

text_qa does not read the passages sent with the request (found for the user's
whole question): it searches cross-dataset discovery for its own question in one
dataset, and answers from what that search returns.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID

from chat_orchestrator.clients.cdd import MAX_TOP_K
from chat_orchestrator.clients.dmm import dataset_name
from chat_orchestrator.profiles import only_tables
from chat_orchestrator.qa import ResultError, ResultStore, TabularQA, TextQA
from chat_orchestrator.qa.results import StoredResult, input_names
from chat_orchestrator.qa.tabular.store import TableSession
from chat_orchestrator.qa.text_qa import (
    DEFAULT_TOP_K,
    DEFAULT_TOP_K_PER_VALUE,
    MAX_VALUE_SEARCHES,
    VALUE_PLACEHOLDER,
)


@dataclass
class AgentContext:
    """What one request gives the agent to work with."""

    question: str
    dataset_ids: list[UUID]
    profiles: dict[UUID, dict[str, Any]]
    token: str | None = field(default=None, repr=False)
    # Results of this request's tabular_qa calls, by name (r1, r2 …)
    results: ResultStore = field(default_factory=ResultStore, repr=False)
    # The tables tabular_qa opened for this request (opened on its first call)
    tables: TableSession | None = field(default=None, repr=False)

    def dataset_names(self) -> dict[UUID, str]:
        return {
            dataset_id: dataset_name(profile) or str(dataset_id)
            for dataset_id, profile in self.profiles.items()
        }

    def close(self) -> None:
        """Delete everything the request built: its results and its tables."""
        try:
            self.results.close()
        finally:
            if self.tables is not None:
                self.tables.close()
                self.tables = None


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    content: str
    # (dataset id, object id) of what the result came from
    sources: tuple[tuple[UUID, str | None], ...] = ()
    # Short note for the step: the question asked, the code that ran
    detail: str | None = None
    # The dataset the step was about, when it has no sources
    about: UUID | None = None

    @property
    def dataset_id(self) -> UUID | None:
        if self.about is not None:
            return self.about
        return self.sources[0][0] if self.sources else None


class Tool(Protocol):
    name: str
    description: str
    parameters: dict[str, Any]

    async def run(self, arguments: dict[str, Any], context: AgentContext) -> ToolResult: ...


def tool_spec(tool: Tool) -> dict[str, Any]:
    """The tool in the OpenAI ``tools`` format."""
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters,
        },
    }


def _dataset_id(value: Any, context: AgentContext) -> tuple[UUID | None, str | None]:
    """The dataset id argument as a UUID of a loaded dataset, or an error message."""
    loaded = ", ".join(str(d) for d in context.profiles) or "none"
    try:
        dataset_id = UUID(str(value))
    except ValueError:
        return None, f"{value!r} is not a dataset id. Loaded datasets: {loaded}."
    if dataset_id not in context.profiles:
        return None, f"Dataset {dataset_id} is not among the loaded datasets: {loaded}."
    return dataset_id, None


INPUTS_PARAMETER: dict[str, Any] = {
    "type": "array",
    "items": {"type": "string"},
    "description": "Names of earlier tabular_qa results this step uses (r1, r2 …), from any "
    "dataset. Optional.",
}


def _question(arguments: dict[str, Any], key: str = "question") -> str | None:
    question = arguments.get(key)
    if isinstance(question, str) and question.strip():
        return question.strip()
    return None


def _passages(value: Any) -> tuple[int | None, str | None]:
    """The ``passages`` argument as a number of passages, or an error message."""
    if value is None:
        return None, None
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None, f"passages must be a whole number from 1 to {MAX_TOP_K}."
    try:
        number = int(value)
    except ValueError:
        return None, f"passages must be a whole number from 1 to {MAX_TOP_K}."
    if not 1 <= number <= MAX_TOP_K:
        return None, f"passages must be from 1 to {MAX_TOP_K}, not {number}."
    return number, None


def _value_column(result: StoredResult, requested: Any) -> tuple[str | None, str | None]:
    """The column of ``result`` that holds the values to search for, or an error."""
    columns = [column for column, _ in result.columns]
    listed = ", ".join(f'"{c}"' for c in columns)
    if isinstance(requested, str) and requested.strip():
        if requested.strip() in columns:
            return requested.strip(), None
        return None, f'{result.name} has no column "{requested}"; its columns: {listed}.'
    candidates = result.text_columns or columns
    if len(candidates) == 1:
        return candidates[0], None
    return (
        None,
        f"Name the column of {result.name} that holds the values in value_column: {listed}.",
    )


class TextQATool:
    """Answers a question from one dataset's text, searched for that question."""

    name = "text_qa"
    description = (
        "Answer a question from the text of one dataset (e.g. encyclopedia articles, "
        "documents, speeches). Only for a dataset whose description lists text: for tables "
        "use tabular_qa, since a search returns only the few rows most similar to the "
        "question, never the whole table; a dataset with only tables is refused. The dataset "
        "is searched for exactly the question you ask, and "
        "the answer comes only from the passages that search returns, cited; or it says they "
        "do not contain the answer. So ask a complete question that stands on its own, with "
        "anything earlier steps found written in: 'How did the 19th-century Encyclopaedia "
        "Britannica describe Larissa?', not 'How does it describe that city?'. Ask only what "
        "this dataset can answer. To check the text against an earlier tabular_qa result, "
        "pass its name in inputs and choose by its number of values: up to "
        f"{MAX_VALUE_SEARCHES} values, give search_each to search once per value (e.g. "
        "'How did the encyclopaedia describe {value}?') and the overall question in question; "
        "more values, ask one general question (e.g. 'Which cities are described as port "
        "cities?'): only the passages mentioning the result's values are used, so ask for "
        "more passages."
    )
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": {
            "question": {
                "type": "string",
                "description": "The complete question to search for and answer, with earlier "
                "results written in.",
            },
            "dataset_id": {"type": "string", "description": "The dataset to search."},
            "inputs": INPUTS_PARAMETER,
            "search_each": {
                "type": "string",
                "description": "Optional, to search once per value of the one result in "
                f"inputs (only when it has at most {MAX_VALUE_SEARCHES} values): the question "
                f"to search for each value, with {VALUE_PLACEHOLDER} where the value goes, "
                f"e.g. 'How did the encyclopaedia describe {VALUE_PLACEHOLDER}?'. question is "
                "then the overall question, answered once from all the passages found.",
            },
            "value_column": {
                "type": "string",
                "description": "With search_each: the column of the result in inputs that "
                "holds the values, when it has more than one text column.",
            },
            "passages": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_TOP_K,
                "description": "How many passages to ask the search for (per search with "
                f"search_each). Default {DEFAULT_TOP_K}, or {DEFAULT_TOP_K_PER_VALUE} per "
                f"value with search_each. Ask for more, up to {MAX_TOP_K}, when a general "
                "question is checked against many values of an earlier result, or when the "
                "answer is spread over many passages.",
            },
        },
        "required": ["question", "dataset_id"],
        "additionalProperties": False,
    }

    def __init__(self, text_qa: TextQA):
        self._text_qa = text_qa

    async def run(self, arguments: dict[str, Any], context: AgentContext) -> ToolResult:
        question = _question(arguments)
        if question is None:
            return ToolResult(ok=False, content="The question argument is missing.")
        try:
            dataset_id = UUID(str(arguments.get("dataset_id")))
        except ValueError:
            dataset_id = None
        if dataset_id not in context.dataset_ids:
            datasets = ", ".join(str(d) for d in context.dataset_ids)
            return ToolResult(
                ok=False,
                content=f"Give the dataset_id of one of this question's datasets: {datasets}.",
            )
        refused = self._refuse_tables_only(dataset_id, context)
        if refused is not None:
            return refused
        try:
            inputs = context.results.get(input_names(arguments.get("inputs")))
        except ResultError as exc:
            return ToolResult(ok=False, about=dataset_id, content=f"Invalid inputs: {exc}.")
        top_k, error = _passages(arguments.get("passages"))
        if error:
            return ToolResult(ok=False, about=dataset_id, content=error)
        search_each = _question(arguments, "search_each")
        if search_each is not None:
            return await self._run_each(
                question, search_each, inputs, arguments, context, dataset_id, top_k
            )
        values = None
        if inputs:
            values = list(dict.fromkeys(v for result in inputs for v in result.text_values()))
        names = ", ".join(result.name for result in inputs)
        dataset_names = context.dataset_names()
        answer = await self._text_qa.answer(
            question,
            dataset_id,
            dataset_names,
            token=context.token,
            values=values,
            values_from=names,
            top_k=top_k,
        )
        using = f", passages mentioning values of {names}" if inputs else ""
        detail = (
            f'searched "{question}" in {dataset_names.get(dataset_id, dataset_id)} → '
            f"{answer.passages_found} passages{using} → "
            f"{'found' if answer.found else 'not found'}"
        )
        return ToolResult(
            ok=answer.ok,
            content=answer.content,
            sources=tuple(answer.sources),
            detail=detail if answer.ok else answer.content,
            about=dataset_id,
        )

    @staticmethod
    def _refuse_tables_only(dataset_id: UUID, context: AgentContext) -> ToolResult | None:
        """Refuse, without searching, a dataset that has only tables: a search returns only
        the few rows most similar to the question, so it cannot count, sum or rank them."""
        profile = context.profiles.get(dataset_id)
        tables = only_tables(profile) if profile is not None else []
        if not tables:
            return None
        name = context.dataset_names().get(dataset_id, str(dataset_id))
        listed = ", ".join(f"{info.file_id} ({info.location})" for info in tables[:10])
        message = (
            f"text_qa is not valid for {name}: it has only tables, so a search would return "
            "only the few rows most similar to the question, never the whole table. Use "
            f"tabular_qa with dataset_id {dataset_id} and the table ids it needs ({listed}), "
            "and change the plan accordingly."
        )
        return ToolResult(ok=False, about=dataset_id, content=message, detail=message)

    async def _run_each(
        self,
        question: str,
        search_each: str,
        inputs: list[StoredResult],
        arguments: dict[str, Any],
        context: AgentContext,
        dataset_id: UUID,
        top_k: int | None,
    ) -> ToolResult:
        """Search once per value of the one input result, then answer once."""

        def refuse(message: str) -> ToolResult:
            return ToolResult(ok=False, about=dataset_id, content=message)

        if VALUE_PLACEHOLDER not in search_each:
            return refuse(f"search_each must contain {VALUE_PLACEHOLDER} where the value goes.")
        if len(inputs) != 1:
            return refuse("search_each needs exactly one earlier result in inputs.")
        result = inputs[0]
        column, error = _value_column(result, arguments.get("value_column"))
        if error or column is None:
            return refuse(error or "No column to take the values from.")
        maximum = self._text_qa.max_value_searches
        values = result.column_values([column], limit=maximum + 1)
        if not values:
            return refuse(f'{result.name} has no values in "{column}".')
        if len(values) > maximum:
            return refuse(
                f'{result.name} has more than {maximum} values in "{column}" '
                f"({result.row_count} rows): searching once per value is only for up to "
                f"{maximum}. Ask one general question with inputs instead, and more passages "
                f"(e.g. passages: {MAX_TOP_K})."
            )
        dataset_names = context.dataset_names()
        answer = await self._text_qa.answer_each(
            question,
            search_each,
            values,
            dataset_id,
            dataset_names,
            token=context.token,
            values_from=f'{result.name} ("{column}")',
            top_k=top_k,
        )
        failed = f", {answer.failed_searches} failed" if answer.failed_searches else ""
        detail = (
            f'searched "{search_each}" for {len(values)} values of {result.name} '
            f"in {dataset_names.get(dataset_id, dataset_id)}{failed} → "
            f"{answer.passages_found} passages → {'found' if answer.found else 'not found'}"
        )
        return ToolResult(
            ok=answer.ok,
            content=answer.content,
            sources=tuple(answer.sources),
            detail=detail if answer.ok else answer.content,
            about=dataset_id,
        )


class TabularQATool:
    """Answers a question over tables of one dataset and earlier results of any dataset."""

    name = "tabular_qa"
    description = (
        "Answer a precise question over one or more tables of one dataset (table files or "
        "tables of its database): a filter, a join, an aggregate, a ranking or a lookup. Name "
        "every table the question needs, by its table id from the dataset's tables; they are "
        "joined in one query. The whole result is saved under a name (r1, r2 …) and you see "
        "its first rows. To use earlier results, pass their names in inputs and refer to them "
        "in the question (e.g. 'total population of the cities in r2'): they can come from "
        "any dataset, and are joined or filtered on in full with this dataset's tables. This "
        "is how results of different datasets are combined. Put a value in the question only "
        "when it is one or two values. Answers with one read-only SQL query. Returns the "
        "query that ran and the result."
    )
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": {
            "question": {"type": "string", "description": "The question to answer."},
            "dataset_id": {"type": "string", "description": "The dataset the tables belong to."},
            "tables": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "description": "The table ids (from the dataset's tables) the question needs.",
            },
            "inputs": INPUTS_PARAMETER,
        },
        "required": ["question", "dataset_id", "tables"],
        "additionalProperties": False,
    }

    def __init__(self, tabular_qa: TabularQA):
        self._tabular_qa = tabular_qa

    async def run(self, arguments: dict[str, Any], context: AgentContext) -> ToolResult:
        question = _question(arguments)
        if question is None:
            return ToolResult(ok=False, content="The question argument is missing.")
        dataset_id, error = _dataset_id(arguments.get("dataset_id"), context)
        if error:
            return ToolResult(ok=False, content=error)
        tables = arguments.get("tables")
        if isinstance(tables, str):
            tables = [tables]
        if not tables and arguments.get("file_id"):
            # Models sometimes name a single table the old way
            tables = [arguments["file_id"]]
        if not isinstance(tables, list) or not any(str(t).strip() for t in tables):
            return ToolResult(ok=False, content="The tables argument is missing.")
        try:
            inputs = context.results.get(input_names(arguments.get("inputs")))
        except ResultError as exc:
            return ToolResult(ok=False, content=f"Invalid inputs: {exc}.")
        if context.tables is None:
            context.tables = self._tabular_qa.session()
        answer = await self._tabular_qa.answer(
            question,
            str(dataset_id),
            context.profiles[dataset_id],
            [str(t) for t in tables],
            tables=context.tables,
            results=context.results,
            inputs=inputs,
        )
        if answer.ok and answer.result is not None:
            used = f" using {', '.join(r.name for r in inputs)}" if inputs else ""
            if answer.databases:
                used += f" on database {', '.join(answer.databases)}"
            detail = (
                f"sql{used} → {answer.result.name} ({answer.result.row_count} rows): {answer.sql}"
            )
        else:
            detail = answer.content
        return ToolResult(
            ok=answer.ok,
            content=answer.content,
            sources=tuple((dataset_id, table_id) for table_id in answer.table_ids)
            or ((dataset_id, None),),
            detail=detail,
        )


def default_tools(text_qa: TextQA, tabular_qa: TabularQA) -> list[Tool]:
    return [TextQATool(text_qa), TabularQATool(tabular_qa)]
