"""Opens the tables of a dataset for querying, read-only: files and database tables.

A dataset's tables come from one or more sources, each a database with any number of
tables:
- **its table files** (CSV, TSV, Parquet, JSON), read from the data root (``/s3`` in
  Kubernetes) and never written to: loaded into one DuckDB database per dataset, one
  table per file (``_tables`` maps file ids to table names), the first time a request
  needs one of them;
- **each database its tables live in** (``dg:DatabaseConnection``): PostgreSQL,
  attached through DuckDB's postgres extension with the service's read-only database
  user (``TableStore.database_source``; a subclass can attach another database
  instead, e.g. a DuckDB file with the same schemas and tables).

Nothing is kept from one request to the next. ``TableStore`` is shared and holds only
settings: where the files are and how databases are reached. Each request opens its
tables through its own ``TableSession``, which builds the files databases in a
temporary folder of its own and remembers what it learned about the tables;
``TableSession.close`` deletes that folder and forgets the rest when the answer is done.

A ``Workspace`` is the set of tables one question needs. ``Workspace.connect`` opens a
fresh in-memory DuckDB, attaches each source read-only, and also the request's results
database when the question uses earlier results (r1, r2 …); shows each table and
result under a short name (a view); then switches file and network access off and
locks the configuration. Nothing a query does can change data, read other files or
attach anything else.
"""

import asyncio
import os
import re
import shutil
import tempfile
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import duckdb

from chat_orchestrator.profiles import (
    ColumnInfo,
    DatabaseInfo,
    FileInfo,
    find_file,
    profile_databases,
    profile_files,
)
from chat_orchestrator.qa.exceptions import TableError
from chat_orchestrator.qa.results import StoredResult

# Text columns with at most this many distinct values are listed in full for the LLM
MAX_LISTED_VALUES = 60
TOP_VALUES = 6
MAX_VALUE_CHARS = 60
MAX_TABLES_PER_QUESTION = 12
# The table in each files database that maps file ids to table names
FILES_INDEX = "_tables"
FILES_ALIAS = "files"
RESULTS_ALIAS = "results"

_READERS = {
    "csv": "read_csv({path}, auto_detect = true, sample_size = -1)",
    "tsv": "read_csv({path}, delim = '\\t', auto_detect = true, sample_size = -1)",
    "parquet": "read_parquet({path})",
    "json": "read_json_auto({path})",
    "jsonl": "read_json_auto({path}, format = 'newline_delimited')",
}


@dataclass(frozen=True)
class DatabaseAccess:
    """How the service reaches the databases datasets live in."""

    user: str | None = None
    password: str | None = field(default=None, repr=False)
    # Where DuckDB finds the postgres extension (installed when the image is built)
    extension_dir: str | None = None
    statement_timeout_ms: int = 30_000


@dataclass(frozen=True)
class Source:
    """A database attached read-only for a question."""

    alias: str
    # "duckdb" (a file) or "postgres"
    kind: str
    # The file path, or the PostgreSQL connection string (which holds the password)
    target: str = field(repr=False)
    # The data is local, so it can be scanned to describe the tables
    local: bool
    # What people call it: "files", "results", or the database name
    label: str


@dataclass(frozen=True)
class Table:
    """A table ready to query, as the LLM sees it."""

    # The id of the table in the profile (a FileObject @id)
    table_id: str
    # The name the SQL uses
    name: str
    file: FileInfo
    source: Source
    schema: str
    table: str
    row_count: int | None
    columns: list[tuple[str, str]]
    description: str


@dataclass(frozen=True)
class Workspace:
    """The tables one question needs, and the sources they come from."""

    dataset_name: str
    tables: list[Table]
    sources: list[Source]
    access: DatabaseAccess = field(repr=False)

    @property
    def databases(self) -> list[str]:
        """The names of the databases (not files) the tables come from."""
        return [s.label for s in self.sources if s.alias != FILES_ALIAS]

    def connect(self, inputs: Sequence[StoredResult] = ()) -> duckdb.DuckDBPyConnection:
        """A fresh read-only connection that shows exactly these tables, and the
        earlier results in ``inputs``, by name."""
        sources = list(self.sources)
        views = [(t.name, t.source.alias, t.schema, t.table) for t in self.tables]
        if inputs:
            paths = {str(result.path) for result in inputs}
            if len(paths) != 1:
                raise TableError("the earlier results belong to different requests")
            sources.append(
                Source(
                    alias=RESULTS_ALIAS,
                    kind="duckdb",
                    target=paths.pop(),
                    local=True,
                    label="results",
                )
            )
            views += [(r.name, RESULTS_ALIAS, "main", r.name) for r in inputs]
        return connect_read_only(sources, views, self.access)


def quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _short(value: Any) -> str:
    text = str(value)
    return text if len(text) <= MAX_VALUE_CHARS else text[:MAX_VALUE_CHARS] + "…"


def _conninfo_value(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def connect_read_only(
    sources: Sequence[Source],
    views: Sequence[tuple[str, str, str, str]],
    access: DatabaseAccess,
) -> duckdb.DuckDBPyConnection:
    """An in-memory DuckDB with the sources attached read-only and a view
    (name → alias.schema.table) per table; then file and network access off and the
    configuration locked."""
    config: dict[str, Any] = {
        "autoload_known_extensions": False,
        "autoinstall_known_extensions": False,
        # DuckDB sees no Python objects, only the attached databases
        "python_enable_replacements": False,
        "threads": 2,
        "memory_limit": "1GB",
    }
    if access.extension_dir:
        config["extension_directory"] = access.extension_dir
    connection = duckdb.connect(":memory:", config=config)
    try:
        if any(source.kind == "postgres" for source in sources):
            connection.execute("LOAD postgres")
        for source in sources:
            options = "TYPE postgres, READ_ONLY" if source.kind == "postgres" else "READ_ONLY"
            connection.execute(
                f"ATTACH {_sql_string(source.target)} AS {quote(source.alias)} ({options})"
            )
        for name, alias, schema, table in views:
            connection.execute(
                f"CREATE VIEW {quote(name)} AS "
                f"SELECT * FROM {quote(alias)}.{quote(schema)}.{quote(table)}"
            )
        connection.execute("SET enable_external_access = false")
        connection.execute("SET lock_configuration = true")
    except BaseException:
        connection.close()
        raise
    return connection


def _sql_name(text: str) -> str:
    """A plain lowercase SQL name from a file or table name; never r1, r2 …, which
    are the names of earlier results."""
    name = re.sub(r"[^0-9a-zA-Z]+", "_", text).strip("_").lower() or "table"
    if name[0].isdigit() or re.fullmatch(r"r\d+", name):
        name = f"t_{name}"
    return name


def _unique(name: str, taken: set[str]) -> str:
    candidate, count = name, 2
    while candidate in taken:
        candidate, count = f"{name}_{count}", count + 1
    taken.add(candidate)
    return candidate


class TableStore:
    """Where table files are read from and how databases are reached. Shared by all
    requests and holds no data: each request opens its tables through ``session()``."""

    def __init__(
        self,
        data_root: str | Path,
        work_dir: str | Path,
        max_file_mb: int = 300,
        databases: DatabaseAccess | None = None,
    ):
        self._data_root = Path(data_root).resolve()
        # Each session's temporary folder is made here
        self._work_dir = Path(work_dir)
        self._max_bytes = max_file_mb * 1024 * 1024
        self._access = databases or DatabaseAccess()

    @property
    def access(self) -> DatabaseAccess:
        return self._access

    def session(self) -> "TableSession":
        """The tables of one request. Close it when the request is done."""
        return TableSession(self, self._work_dir)

    # ------------------------------------------------------------------ files

    def resolve(self, content_url: str | None) -> Path:
        """The local path of a profile's ``contentUrl``, inside the data root.

        ``s3://dataset/<id>/x.csv`` and ``/s3/dataset/<id>/x.csv`` both map to
        ``<DATA_ROOT>/dataset/<id>/x.csv``.
        """
        if not content_url:
            raise TableError("the file has no location in the profile")
        relative = content_url
        for prefix in ("s3://", "/s3/"):
            if relative.startswith(prefix):
                relative = relative[len(prefix) :]
                break
        path = (self._data_root / relative.lstrip("/")).resolve()
        if not path.is_relative_to(self._data_root):
            raise TableError("the file lies outside the data folder")
        return path

    def available_files(
        self, files: Sequence[FileInfo]
    ) -> tuple[list[tuple[FileInfo, Path, os.stat_result]], dict[str, str]]:
        """The table files that can be loaded, and why the others cannot."""
        present, problems = [], {}
        for file in files:
            try:
                path = self.resolve(file.content_url)
                stat = path.stat()
            except TableError as exc:
                problems[file.file_id] = f"{file.name}: {exc}"
                continue
            except FileNotFoundError:
                problems[file.file_id] = f"{file.name} is not available locally ({path})"
                continue
            if stat.st_size > self._max_bytes:
                problems[file.file_id] = (
                    f"{file.name} is {stat.st_size // (1024 * 1024)} MB, above the "
                    f"{self._max_bytes // (1024 * 1024)} MB limit"
                )
                continue
            present.append((file, path, stat))
        return present, problems

    @staticmethod
    def build_files_database(
        present: Sequence[tuple[FileInfo, Path, os.stat_result]], db_path: Path
    ) -> None:
        """One DuckDB database with a table per file, written to a temporary file
        and moved into place when complete. The files are only read."""
        temporary = db_path.with_name(f"{db_path.stem}.{uuid.uuid4().hex}.tmp")
        taken: set[str] = {FILES_INDEX}
        try:
            with duckdb.connect(str(temporary)) as connection:
                connection.execute(
                    f"CREATE TABLE {FILES_INDEX} (file_id VARCHAR, table_name VARCHAR, "
                    "file_name VARCHAR)"
                )
                for file, path, _ in present:
                    name = _unique(_sql_name(PurePosixPath(file.name).stem), taken)
                    reader = _READERS[file.table_format or "csv"].format(
                        path=_sql_string(str(path))
                    )
                    try:
                        connection.execute(f"CREATE TABLE {quote(name)} AS SELECT * FROM {reader}")
                    except duckdb.Error as exc:
                        raise TableError(
                            f"cannot read {file.name} as {file.table_format}: {exc}"
                        ) from exc
                    connection.execute(
                        f"INSERT INTO {FILES_INDEX} VALUES (?, ?, ?)",
                        [file.file_id, name, file.name],
                    )
            os.replace(temporary, db_path)
        finally:
            for leftover in (temporary, temporary.with_name(temporary.name + ".wal")):
                leftover.unlink(missing_ok=True)

    @staticmethod
    def read_files_index(db_path: Path) -> dict[str, str]:
        with duckdb.connect(str(db_path), read_only=True) as connection:
            rows = connection.execute(f"SELECT file_id, table_name FROM {FILES_INDEX}").fetchall()
        return dict(rows)

    # -------------------------------------------------------------- databases

    def database_source(self, database: DatabaseInfo, alias: str) -> Source:
        """How to attach one of the dataset's databases: its PostgreSQL database, with
        the read-only database user. Raises ``TableError`` when it cannot be reached."""
        match = re.fullmatch(
            r"postgres(?:ql)?://([^/:@]+)(?::(\d+))?/([^/?#]+)", database.url or ""
        )
        if match is None:
            raise TableError(f"database {database.name} has no usable PostgreSQL address")
        if not self._access.user:
            raise TableError("no database user is configured (DATABASE_USER)")
        host, port, name = match.groups()
        parts = {
            "host": host,
            "port": port or "5432",
            "dbname": name,
            "user": self._access.user,
            "password": self._access.password or "",
            # A second guard next to the read-only user and the read-only attach
            "options": (
                "-c default_transaction_read_only=on "
                f"-c statement_timeout={self._access.statement_timeout_ms}"
            ),
            "connect_timeout": "10",
        }
        conninfo = " ".join(f"{key}={_conninfo_value(value)}" for key, value in parts.items())
        return Source(
            alias=alias, kind="postgres", target=conninfo, local=False, label=database.name
        )

    def describe_now(
        self, file: FileInfo, source: Source, schema: str, table: str
    ) -> tuple[int | None, list[tuple[str, str]], str]:
        view = "t"
        where = (
            f"table {schema}.{table} of database {source.label}"
            if file.is_database_table
            else f"from file {file.name}"
        )
        try:
            connection = connect_read_only(
                [source], [(view, source.alias, schema, table)], self._access
            )
        except duckdb.Error as exc:
            raise TableError(f"cannot open {where}: {exc}") from exc
        try:
            described = connection.execute(f"DESCRIBE {view}").fetchall()
            columns = [(name, column_type) for name, column_type, *_ in described]
            if not source.local:
                return _describe_from_profile(file, columns, where)

            row_count = connection.execute(f"SELECT count(*) FROM {view}").fetchone()[0]
            summary = connection.execute(f"SUMMARIZE {view}").fetchall()
            lines = []
            for name, column_type, minimum, maximum, approx_unique, *_ in summary:
                quoted = quote(name)
                line = f"- {quoted} {column_type}"
                if column_type == "VARCHAR":
                    if approx_unique <= MAX_LISTED_VALUES:
                        values = connection.execute(
                            f"SELECT DISTINCT {quoted} FROM {view} WHERE {quoted} IS NOT NULL "
                            f"ORDER BY 1 LIMIT {MAX_LISTED_VALUES}"
                        ).fetchall()
                        listed = ", ".join(_sql_string(_short(v[0])) for v in values)
                        line += f", {len(values)} distinct values: {listed}"
                    else:
                        top = connection.execute(
                            f"SELECT {quoted}, count(*) AS n FROM {view} "
                            f"WHERE {quoted} IS NOT NULL GROUP BY 1 ORDER BY n DESC "
                            f"LIMIT {TOP_VALUES}"
                        ).fetchall()
                        listed = ", ".join(_sql_string(_short(v[0])) for v in top)
                        line += f", about {approx_unique} distinct values, most common: {listed}"
                elif minimum is not None:
                    line += f", min {_short(minimum)}, max {_short(maximum)}"
                lines.append(line)
            text = f" ({row_count} rows) {where}. Columns:\n" + "\n".join(lines)
            return row_count, columns, text
        except duckdb.Error as exc:
            raise TableError(f"cannot read {where}: {exc}") from exc
        finally:
            connection.close()


class TableSession:
    """The tables of one request: the files databases built for it, in a temporary
    folder of its own, and what was learned about the tables. ``close`` deletes the
    folder and forgets the rest; nothing is kept for the next request."""

    def __init__(self, store: TableStore, parent: Path):
        self._store = store
        self._parent = parent
        self._folder: Path | None = None
        self._closed = False
        self._locks: dict[str, asyncio.Lock] = {}
        # Dataset id → (its files database, file id → table name)
        self._file_tables: dict[str, tuple[Path, dict[str, str]]] = {}
        self._descriptions: dict[tuple[str, str, str], tuple[int | None, list, str]] = {}

    @property
    def folder(self) -> Path | None:
        """The session's temporary folder, once a files database was built."""
        return self._folder

    def close(self) -> None:
        """Delete this request's files databases and forget what was learned."""
        self._closed = True
        self._file_tables.clear()
        self._descriptions.clear()
        self._locks.clear()
        if self._folder is not None:
            shutil.rmtree(self._folder, ignore_errors=True)
            self._folder = None

    async def open(
        self, dataset_id: str, profile: dict[str, Any], table_refs: Sequence[str]
    ) -> Workspace:
        """The tables a question needs, by their ids (or names) in the profile."""
        if self._closed:
            raise TableError("this request's tables were already closed")
        dataset_name = str(profile.get("name") or "Unnamed dataset")
        all_tables = [f for f in profile_files(profile) if f.table_format]
        refs = list(dict.fromkeys(str(r).strip() for r in table_refs if str(r).strip()))
        if not refs:
            raise TableError("no tables were named")
        if len(refs) > MAX_TABLES_PER_QUESTION:
            raise TableError(f"at most {MAX_TABLES_PER_QUESTION} tables per question")
        chosen: list[FileInfo] = []
        for ref in refs:
            file = find_file(profile, ref) or next(
                (f for f in all_tables if f.location == ref), None
            )
            if file is None or not file.table_format:
                listed = "; ".join(f"{f.file_id} ({f.location})" for f in all_tables[:40])
                raise TableError(f"no table {ref!r} in {dataset_name}. Tables: {listed or 'none'}")
            chosen.append(file)

        sources: list[Source] = []
        placed: list[tuple[FileInfo, Source, str, str]] = []
        file_tables = [f for f in chosen if not f.is_database_table]
        if file_tables:
            every_file = [f for f in all_tables if not f.is_database_table]
            source, names, problems = await self._files_source(dataset_id, every_file)
            for file in file_tables:
                if source is None or file.file_id not in names:
                    raise TableError(problems.get(file.file_id, f"{file.name} was not loaded"))
                placed.append((file, source, "main", names[file.file_id]))
            sources.append(source)

        databases = profile_databases(profile)
        by_database: dict[str, Source] = {}
        for file in (f for f in chosen if f.is_database_table):
            database = databases.get(file.database_id or "")
            if database is None:
                raise TableError(f"the profile does not say which database holds {file.name}")
            if database.database_id not in by_database:
                taken = {s.alias for s in sources} | {FILES_ALIAS, RESULTS_ALIAS}
                alias = _unique(_sql_name(database.name), taken)
                by_database[database.database_id] = self._store.database_source(database, alias)
                sources.append(by_database[database.database_id])
            schema, table = file.schema_and_table
            placed.append((file, by_database[database.database_id], schema, table))

        taken = {s.alias for s in sources} | {FILES_ALIAS, RESULTS_ALIAS}
        tables = []
        for file, source, schema, table in placed:
            base = table if file.is_database_table else PurePosixPath(file.name).stem
            name = _unique(_sql_name(base), taken)
            row_count, columns, description = await self._describe(file, source, schema, table)
            tables.append(
                Table(
                    table_id=file.file_id,
                    name=name,
                    file=file,
                    source=source,
                    schema=schema,
                    table=table,
                    row_count=row_count,
                    columns=columns,
                    description=f'Table "{name}"{description}',
                )
            )
        return Workspace(dataset_name, tables, sources, self._store.access)

    async def _describe(
        self, file: FileInfo, source: Source, schema: str, table: str
    ) -> tuple[int | None, list[tuple[str, str]], str]:
        """Columns, types, ranges and typical values (computed once per table)."""
        key = (source.target if source.local else source.label, schema, table)
        if key not in self._descriptions:
            self._descriptions[key] = await asyncio.to_thread(
                self._store.describe_now, file, source, schema, table
            )
        return self._descriptions[key]

    async def _files_source(
        self, dataset_id: str, files: Sequence[FileInfo]
    ) -> tuple[Source | None, dict[str, str], dict[str, str]]:
        """The dataset's files database (built the first time this request needs it),
        the table name of each file in it, and why some files are not in it."""
        present, problems = self._store.available_files(files)
        if not present:
            return None, {}, problems
        async with self._locks.setdefault(dataset_id, asyncio.Lock()):
            entry = self._file_tables.get(dataset_id)
            if entry is None:
                safe_id = re.sub(r"[^0-9a-zA-Z-]", "_", dataset_id)
                db_path = self._new_folder() / f"{safe_id}.duckdb"
                await asyncio.to_thread(self._store.build_files_database, present, db_path)
                tables = await asyncio.to_thread(self._store.read_files_index, db_path)
                entry = self._file_tables[dataset_id] = (db_path, tables)
        db_path, tables = entry
        source = Source(
            alias=FILES_ALIAS, kind="duckdb", target=str(db_path), local=True, label="files"
        )
        return source, tables, problems

    def _new_folder(self) -> Path:
        if self._folder is None:
            self._parent.mkdir(parents=True, exist_ok=True)
            self._folder = Path(tempfile.mkdtemp(prefix="dg-tables-", dir=self._parent))
        return self._folder


def _profiled_column(name: str, column_type: str, info: ColumnInfo | None) -> str:
    """A column with its database type and what the profile says about it."""
    line = f"- {quote(name)} {column_type}"
    if info is not None:
        if info.unique_count is not None:
            line += f", {info.unique_count} distinct values"
        if info.minimum is not None and info.maximum is not None:
            line += f", min {_short(info.minimum)}, max {_short(info.maximum)}"
        if info.samples:
            line += ", e.g. " + ", ".join(_sql_string(s) for s in info.samples)
    return line


def _describe_from_profile(
    file: FileInfo, columns: list[tuple[str, str]], where: str
) -> tuple[int | None, list[tuple[str, str]], str]:
    """A remote table can be large: its types come from the database, the rest from
    the profile's statistics, without scanning the data."""
    profiled = {c.name: c for c in file.columns}
    lines = [
        _profiled_column(name, column_type, profiled.get(name)) for name, column_type in columns
    ]
    rows = file.row_count
    count = f" (about {rows} rows)" if rows else ""
    return rows, columns, f"{count} {where}. Columns:\n" + "\n".join(lines)
