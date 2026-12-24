"""tabular_qa: answers a question over the tables of one dataset, with SQL.

The tables the question needs, files or tables of a database, are opened read-only
under short names (``store.Workspace``), through the request's ``TableSession``, which
the caller closes when the request is done. The LLM writes one DuckDB SELECT over them,
joining them as needed; it can also use earlier results of the same request (r1, r2 …)
as tables, and nested data works in SQL too (struct fields, ``unnest``, JSON paths).
The query is checked and run by ``executor.execute_sql``; if it fails, the error goes
back to the LLM for one more try. The
answer is saved in full as the next result; the agent sees a preview.
"""

import asyncio
from collections.abc import Sequence
from typing import Any

from chat_orchestrator.llm import ChatModel, ask, extract_code
from chat_orchestrator.qa.exceptions import ResultError, TableError
from chat_orchestrator.qa.models import QueryOutcome, TabularAnswer
from chat_orchestrator.qa.prompts import TABULAR_QA_PROMPT
from chat_orchestrator.qa.results import ResultStore, StoredResult
from chat_orchestrator.qa.tabular.executor import execute_sql
from chat_orchestrator.qa.tabular.store import TableSession, TableStore, Workspace

MAX_ERROR_CHARS = 500


class TabularQA:
    """Answers over tables of a dataset and keeps the answer as a named result."""

    def __init__(
        self,
        llm: ChatModel,
        model: str,
        store: TableStore,
        *,
        max_tokens: int = 4096,
        retries: int = 1,
        thinking: bool = True,
    ):
        self._llm = llm
        self._model = model
        self._store = store
        self._max_tokens = max_tokens
        self._retries = retries
        # False: ask the model to write the SQL without its reasoning phase
        self._thinking = thinking

    def session(self) -> TableSession:
        """The tables of one request; close it when the request is done."""
        return self._store.session()

    async def answer(
        self,
        question: str,
        dataset_id: str,
        profile: dict[str, Any],
        table_refs: Sequence[str],
        *,
        tables: TableSession,
        results: ResultStore,
        inputs: Sequence[StoredResult] = (),
    ) -> TabularAnswer:
        """Answer over the named tables of the dataset, opened in ``tables`` (the
        request's session), using the earlier results in ``inputs``; the answer is saved
        in ``results`` under the next name."""
        try:
            workspace = await tables.open(dataset_id, profile, table_refs)
        except TableError as exc:
            return TabularAnswer(
                ok=False,
                content=f"Cannot use those tables: {exc}",
                error="The tables could not be opened.",
            )
        table_ids = [table.table_id for table in workspace.tables]
        names = ", ".join(table.name for table in workspace.tables)

        outcome = await self._query(workspace, question, inputs)
        if not outcome.ok:
            return TabularAnswer(
                ok=False,
                table_ids=table_ids,
                sql=outcome.sql,
                content=(
                    f"Could not answer over {names}: {outcome.error} (query: {outcome.sql[:300]!r})"
                ),
                error="No working query could be written for this question.",
            )
        try:
            saved = results.add(
                outcome.value, f'from tabular_qa on {names}: "{question}"', cut=outcome.cut
            )
        except ResultError as exc:
            return TabularAnswer(
                ok=False,
                table_ids=table_ids,
                content=f"Cannot keep the result: {exc}",
                error="The result could not be saved.",
            )
        return TabularAnswer(
            ok=True,
            databases=workspace.databases,
            table_ids=table_ids,
            sql=outcome.sql,
            result=saved,
            content=_report(workspace, outcome.sql, inputs, saved),
        )

    @staticmethod
    def describe(workspace: Workspace, inputs: Sequence[StoredResult]) -> str:
        """The tables, how they may join, and the earlier results, as the LLM sees them."""
        parts = [f"Dataset: {workspace.dataset_name}"]
        parts += [table.description for table in workspace.tables]
        keys = _shared_columns(workspace)
        if keys:
            parts.append(
                "Columns with the same name in several tables (possible join keys): "
                + "; ".join(keys)
            )
        if inputs:
            parts.append("Earlier results (tables):\n" + "\n".join(r.describe() for r in inputs))
        return "\n\n".join(parts)

    async def _query(
        self,
        workspace: Workspace,
        question: str,
        inputs: Sequence[StoredResult],
    ) -> QueryOutcome:
        """Ask the LLM for a query, have it run, and give the error back if it fails."""
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": TABULAR_QA_PROMPT},
            {
                "role": "user",
                "content": f"{self.describe(workspace, inputs)}\n\nQuestion: {question}",
            },
        ]
        outcome = QueryOutcome(ok=False, sql="")
        for _ in range(self._retries + 1):
            reply = await ask(
                self._llm,
                self._model,
                messages,
                max_tokens=self._max_tokens,
                enable_thinking=None if self._thinking else False,
            )
            sql = extract_code(reply, ("sql", "duckdb")).strip().rstrip(";").strip()
            outcome = QueryOutcome(ok=False, sql=sql)
            if not sql:
                outcome.error = "the model wrote no query"
            else:
                try:
                    outcome.value, outcome.cut = await execute_sql(workspace, sql, inputs)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # a generated query can fail in any way
                    outcome.error = _explain(exc)
                else:
                    outcome.ok = True
                    return outcome
            messages += [
                {"role": "assistant", "content": f"```sql\n{sql}\n```"},
                {
                    "role": "user",
                    "content": f"That query failed: {outcome.error}\nWrite a corrected query.",
                },
            ]
        return outcome


def _shared_columns(workspace: Workspace) -> list[str]:
    """Columns whose name appears in more than one of the tables."""
    seen: dict[str, list[str]] = {}
    for table in workspace.tables:
        for column, _ in table.columns:
            seen.setdefault(column.lower(), []).append(f'{table.name}."{column}"')
    return [" = ".join(places) for places in seen.values() if len(places) > 1]


def _report(
    workspace: Workspace,
    sql: str,
    inputs: Sequence[StoredResult],
    saved: StoredResult,
) -> str:
    """What the agent reads: where the answer came from, the query, and the result."""
    tables = ", ".join(
        f"{t.name} ({t.file.location}"
        + (f", {t.row_count} rows" if t.row_count is not None else "")
        + ")"
        for t in workspace.tables
    )
    used = ""
    if inputs:
        listed = ", ".join(f"{r.name} ({r.row_count} rows)" for r in inputs)
        used = f"Earlier results used: {listed}\n"
    return (
        f"Dataset: {workspace.dataset_name}\nTables: {tables}\n"
        f"{used}```sql\n{sql}\n```\n"
        f"Result: {saved.preview()}"
    )


def _explain(exc: Exception) -> str:
    """A failure as one short line for the LLM."""
    text = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    return text[:MAX_ERROR_CHARS]
