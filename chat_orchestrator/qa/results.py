"""Results kept for one request, so later steps can use them in full.

Every tabular_qa result is saved under a name (r1, r2 …) until the request ends, as a
table in a temporary DuckDB database of the request (``results.duckdb`` in its own
temporary folder, deleted by ``ResultStore.close`` when the request ends). The agent
sees only a preview of it. A later step passes the name in ``inputs`` instead of
copying values: tabular_qa's query sees the whole result as a table (the results
database is attached read-only next to the dataset's tables), and text_qa keeps only
the passages that mention its text values. This way a large intermediate result is
never cut off or retyped by the model, and only its first rows are held in memory.
"""

import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from chat_orchestrator.qa.exceptions import ResultError
from chat_orchestrator.qa.formatting import format_cell, format_rows

MAX_STORED_ROWS = 100_000
PREVIEW_ROWS = 20
# Rows kept in memory per result: for the preview and the samples in its description
HEAD_ROWS = 200
MAX_RESULTS = 30
MAX_SAMPLES = 3
NAME = re.compile(r"^r\d+$")
RESULTS_FILE = "results.duckdb"


def as_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """A query's rows with plain, unique column names (SQL allows repeated names)."""
    names: list[str] = []
    for column in frame.columns:
        name = str(column) if str(column).strip() else "value"
        base, count = name, 2
        while name in names:
            name, count = f"{base}_{count}", count + 1
        names.append(name)
    frame = frame.copy()
    frame.columns = names
    return frame.reset_index(drop=True)


def _rows(count: int) -> str:
    return f"{count} row" if count == 1 else f"{count} rows"


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _is_text(column_type: str) -> bool:
    return column_type.upper() in ("VARCHAR", "TEXT", "STRING")


@dataclass
class StoredResult:
    """A saved result: its table in the request's results database, and its first rows."""

    name: str
    # What produced it, e.g. 'tabular_qa on cities: "which cities …"'
    origin: str
    row_count: int
    # (column, DuckDB type)
    columns: list[tuple[str, str]]
    # The first HEAD_ROWS rows
    head: pd.DataFrame = field(repr=False)
    # The results database that holds the whole table
    path: Path = field(repr=False)
    # True when the result had more than MAX_STORED_ROWS rows and was cut there
    cut: bool = False

    def describe(self) -> str:
        """The result as a table description for the SQL prompt."""
        size = _rows(self.row_count) + (", cut at the storage limit" if self.cut else "")
        lines = [f'"{self.name}" ({size}), {self.origin}. Columns:']
        for column, column_type in self.columns:
            samples = [format_cell(v) for v in self.head[column].dropna().unique()[:MAX_SAMPLES]]
            example = f", e.g. {', '.join(samples)}" if samples else ""
            lines.append(f'- "{column}" {column_type}{example}')
        return "\n".join(lines)

    def preview(self) -> str:
        """What the agent sees: the name, the size and the first rows."""
        shown = min(self.row_count, PREVIEW_ROWS)
        heading = f"Saved as {self.name}: {_rows(self.row_count)}"
        if self.cut:
            heading += f" (more rows were cut at {MAX_STORED_ROWS})"
        if self.row_count > shown:
            heading += f"; the first {shown} are shown"
        heading += f'. To use it in a later step, pass inputs: ["{self.name}"].'
        if not self.row_count:
            return f"{heading}\nThe result has no rows."
        rows = list(self.head.head(shown).itertuples(index=False, name=None))
        table = format_rows(list(self.head.columns), rows, truncated=False)
        return heading + "\n" + table.split("\n", 1)[1]

    @property
    def text_columns(self) -> list[str]:
        return [column for column, column_type in self.columns if _is_text(column_type)]

    def text_values(self, limit: int = 5000) -> list[str]:
        """Distinct text values of the result, for picking the passages that mention
        them (read from the results database)."""
        return self.column_values(self.text_columns, limit)

    def column_values(self, columns: list[str], limit: int = 5000) -> list[str]:
        """Distinct non-empty values of these columns, as text, in the result's order."""
        values: dict[str, None] = {}
        if not columns:
            return []
        with duckdb.connect(str(self.path), read_only=True) as connection:
            for column in columns:
                rows = connection.execute(
                    f"SELECT {_quote(column)}, min(rowid) AS first_row FROM {_quote(self.name)} "
                    f"WHERE {_quote(column)} IS NOT NULL GROUP BY 1 ORDER BY first_row "
                    f"LIMIT {int(limit)}"
                ).fetchall()
                for value, _ in rows:
                    text = " ".join(str(value).split())
                    if text:
                        values.setdefault(text, None)
                    if len(values) >= limit:
                        return list(values)
        return list(values)


class ResultStore:
    """The saved results of one request, as tables in a temporary DuckDB database.

    The database is created with the first result and deleted by ``close``. Results
    are written one at a time (the agent runs one tool call after the other); queries
    attach the database read-only.
    """

    def __init__(
        self,
        directory: str | Path | None = None,
        *,
        max_rows: int = MAX_STORED_ROWS,
        max_results: int = MAX_RESULTS,
    ):
        self._parent = Path(directory) if directory else None
        self.max_rows = max_rows
        self.max_results = max_results
        self._folder: Path | None = None
        self._results: dict[str, StoredResult] = {}

    @property
    def names(self) -> list[str]:
        return list(self._results)

    @property
    def path(self) -> Path | None:
        """The results database, once a result was saved."""
        return self._folder / RESULTS_FILE if self._folder else None

    def add(self, frame: pd.DataFrame, origin: str, *, cut: bool = False) -> StoredResult:
        """Save a result under the next name; ``cut`` says the query already stopped
        fetching at the limit."""
        if len(self._results) >= self.max_results:
            raise ResultError(f"no more than {self.max_results} results can be kept")
        frame = as_frame(frame)
        cut = cut or len(frame) > self.max_rows
        if cut:
            frame = frame.head(self.max_rows)
        if self._folder is None:
            if self._parent is not None:
                self._parent.mkdir(parents=True, exist_ok=True)
            self._folder = Path(tempfile.mkdtemp(prefix="dg-results-", dir=self._parent))
        name = f"r{len(self._results) + 1}"
        path = self._folder / RESULTS_FILE
        try:
            with duckdb.connect(str(path)) as connection:
                connection.register("frame", frame)
                connection.execute(f"CREATE TABLE {_quote(name)} AS SELECT * FROM frame")
                connection.unregister("frame")
                described = connection.execute(f"DESCRIBE {_quote(name)}").fetchall()
        except duckdb.Error as exc:
            raise ResultError(f"the result could not be saved: {exc}") from exc
        result = StoredResult(
            name=name,
            origin=origin,
            row_count=len(frame),
            columns=[(column, column_type) for column, column_type, *_ in described],
            head=frame.head(HEAD_ROWS).copy(),
            path=path,
            cut=cut,
        )
        self._results[name] = result
        return result

    def get(self, names: list[str]) -> list[StoredResult]:
        found: list[StoredResult] = []
        for name in names:
            key = str(name).strip()
            if key not in self._results:
                saved = ", ".join(self._results) or "none yet"
                raise ResultError(f"there is no result {key!r}; saved results: {saved}")
            if self._results[key] not in found:
                found.append(self._results[key])
        return found

    def close(self) -> None:
        """Delete the request's results database."""
        if self._folder is not None:
            shutil.rmtree(self._folder, ignore_errors=True)
            self._folder = None
        self._results.clear()


def input_names(value: Any) -> list[str]:
    """The ``inputs`` argument of a tool call as a list of result names."""
    if value in (None, "", []):
        return []
    if isinstance(value, str):
        value = [part for part in re.split(r"[,\s]+", value) if part]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ResultError('inputs must be a list of result names, e.g. ["r1"]')
    bad = [v for v in value if not NAME.match(v.strip())]
    if bad:
        raise ResultError(f"{', '.join(map(repr, bad))} are not result names (r1, r2 …)")
    return [v.strip() for v in value]
