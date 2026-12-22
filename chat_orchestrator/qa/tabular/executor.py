"""Runs the SQL the LLM wrote: the one place in the service that does.

``execute_sql`` runs it in DuckDB, in a worker thread of the service:
- only a single SELECT is accepted, and in it no table function but a few that only
  produce rows (``unnest``, ``range`` …) and none of the functions that run SQL text or
  show settings (``check_select``): ``query('…')``, ``postgres_query``,
  ``duckdb_databases()`` (which would show connection strings) and the like;
- the connection is the workspace's (``store.Workspace.connect``): every source
  attached read-only (the dataset's files database, its PostgreSQL database, and the
  request's results database when earlier results are used), the tables and results
  shown as views, file and network access off, no automatic extensions, and the
  configuration locked;
- the query is interrupted at ``SQL_TIMEOUT``.
"""

import asyncio
import json
from collections.abc import Sequence
from typing import Any

import duckdb
import pandas as pd

from chat_orchestrator.qa.exceptions import CodeRefused
from chat_orchestrator.qa.results import MAX_STORED_ROWS, StoredResult
from chat_orchestrator.qa.tabular.store import Workspace

SQL_TIMEOUT = 30.0
# Table functions a query may use: they only produce rows from their arguments
ALLOWED_TABLE_FUNCTIONS = frozenset(
    {"unnest", "range", "generate_series", "json_each", "json_tree"}
)
# Functions that show the service's settings or environment
REFUSED_FUNCTIONS = frozenset({"getenv", "current_setting"})


def _functions(node: Any, table_functions: set[str], functions: set[str]) -> None:
    """Collect the names of the table functions and other functions in a parsed query."""
    if isinstance(node, dict):
        if node.get("type") == "TABLE_FUNCTION":
            inner = node.get("function") or {}
            if isinstance(inner, dict) and inner.get("function_name"):
                table_functions.add(str(inner["function_name"]).lower())
        if node.get("class") == "FUNCTION" and node.get("function_name"):
            functions.add(str(node["function_name"]).lower())
        for value in node.values():
            _functions(value, table_functions, functions)
    elif isinstance(node, list):
        for value in node:
            _functions(value, table_functions, functions)


def check_select(connection: duckdb.DuckDBPyConnection, sql: str) -> None:
    """Refuse anything but a single SELECT statement (the connection is read-only anyway)."""
    try:
        statements = connection.extract_statements(sql)
    except duckdb.Error as exc:
        raise CodeRefused(f"the query does not parse: {exc}") from exc
    if len(statements) != 1:
        raise CodeRefused(f"expected one statement, got {len(statements)}")
    if statements[0].type != duckdb.StatementType.SELECT:
        raise CodeRefused(f"only SELECT queries are allowed, not {statements[0].type.name}")
    try:
        tree = json.loads(connection.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
    except (duckdb.Error, TypeError, ValueError) as exc:
        raise CodeRefused(f"the query cannot be checked: {exc}") from exc
    if tree.get("error"):
        raise CodeRefused(f"the query cannot be checked: {tree.get('error_message', '')}")
    table_functions: set[str] = set()
    functions: set[str] = set()
    _functions(tree, table_functions, functions)
    refused = sorted((table_functions - ALLOWED_TABLE_FUNCTIONS) | (functions & REFUSED_FUNCTIONS))
    if refused:
        raise CodeRefused(f"the query uses functions that are not allowed: {', '.join(refused)}")


def run_select(
    connection: duckdb.DuckDBPyConnection, sql: str, max_rows: int = MAX_STORED_ROWS
) -> tuple[list[str], list[tuple[Any, ...]], bool]:
    """Run the query; returns the column names, up to ``max_rows`` rows, and whether
    there were more rows."""
    check_select(connection, sql)
    cursor = connection.execute(sql)
    columns = [entry[0] for entry in cursor.description or []]
    rows = cursor.fetchmany(max_rows + 1)
    return columns, rows[:max_rows], len(rows) > max_rows


async def execute_sql(
    workspace: Workspace, sql: str, inputs: Sequence[StoredResult] = ()
) -> tuple[pd.DataFrame, bool]:
    """Run the query on its own read-only connection to the workspace's tables and the
    earlier results in ``inputs``; returns the rows (up to ``MAX_STORED_ROWS``) and
    whether more were cut off.

    At the timeout the query is interrupted, and the connection is closed only once
    the worker thread has stopped.
    """
    connection = await asyncio.to_thread(workspace.connect, inputs)
    future = asyncio.get_running_loop().run_in_executor(None, run_select, connection, sql)
    try:
        done, _ = await asyncio.wait({future}, timeout=SQL_TIMEOUT)
        if not done:
            connection.interrupt()
            try:
                await future
            except duckdb.Error:
                pass
            raise TimeoutError(f"the query took longer than {SQL_TIMEOUT:g} s")
        columns, rows, cut = future.result()
    finally:
        if future.done():
            connection.close()
    return pd.DataFrame.from_records(rows, columns=columns), cut
