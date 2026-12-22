"""Reading Croissant profiles: files, database tables, their columns, and a short
summary for the LLM.

A profile (as DMM returns it with ``format=croissant``) lists its data in
``distribution`` and the structure in ``recordSet``:
- files are ``cr:FileObject`` entries with an ``s3://`` ``contentUrl``;
- a database is a ``dg:DatabaseConnection`` (``contentUrl`` ``postgresql://host:port/db``,
  no credentials), and each of its tables a ``cr:FileObject`` with ``encodingFormat``
  ``text/sql``, ``containedIn`` pointing at the connection and ``contentUrl``
  ``db.schema.table`` (sometimes empty: then the table is ``public.<name>``);
- tables (files or database tables) have ``field`` entries whose
  ``source.fileObject.@id`` names them; documents (PDFs and the like) have a record
  set named after the file, with a ``summary`` and ``keywords``.
"""

from collections import Counter
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID

# Formats tabular_qa can read, by MIME type and by file extension
TABLE_FORMATS = {
    "text/csv": "csv",
    "application/csv": "csv",
    "text/tab-separated-values": "tsv",
    "application/vnd.apache.parquet": "parquet",
    "application/x-parquet": "parquet",
    "application/parquet": "parquet",
    "application/jsonl": "jsonl",
    "application/x-ndjson": "jsonl",
    "application/json": "json",
    # A table of a database (see DatabaseInfo); not a file
    "text/sql": "database",
}
TABLE_EXTENSIONS = {
    ".csv": "csv",
    ".tsv": "tsv",
    ".parquet": "parquet",
    ".jsonl": "jsonl",
    ".ndjson": "jsonl",
    ".json": "json",
}

MAX_DESCRIPTION_CHARS = 600
MAX_COLUMNS = 40
MAX_TABLES = 60
# Above this many tables the summary lists each table's columns on one line
MAX_DETAILED_TABLES = 12
DEFAULT_SCHEMA = "public"
MAX_SAMPLES = 4
MAX_SAMPLE_CHARS = 40


@dataclass
class ColumnInfo:
    name: str
    data_type: str | None = None
    samples: list[str] = field(default_factory=list)
    unique_count: int | None = None
    row_count: int | None = None
    minimum: Any = None
    maximum: Any = None


@dataclass
class FileInfo:
    file_id: str
    name: str
    encoding_format: str | None
    content_url: str | None
    size: str | None
    columns: list[ColumnInfo] = field(default_factory=list)
    summary: str | None = None
    keywords: list[str] = field(default_factory=list)
    # For a database table: the @id of its DatabaseConnection
    database_id: str | None = None

    @property
    def table_format(self) -> str | None:
        """How tabular_qa reads it ("csv", "parquet" … or "database" for a table of a
        database), or None when it is not a table.

        JSON counts as a table only when the profiler found columns in it.
        """
        if self.database_id is not None:
            return "database"
        fmt = TABLE_FORMATS.get((self.encoding_format or "").lower())
        if fmt == "database":
            return None
        if fmt is None:
            fmt = TABLE_EXTENSIONS.get(PurePosixPath(self.name).suffix.lower())
        if fmt == "json" and not self.columns:
            return None
        return fmt

    @property
    def is_database_table(self) -> bool:
        return self.database_id is not None

    @property
    def schema_and_table(self) -> tuple[str, str]:
        """For a database table: its schema and name inside the database."""
        parts = (self.content_url or "").split(".")
        if len(parts) >= 3:
            return parts[-2], parts[-1]
        if len(parts) == 2:
            return parts[0], parts[1]
        return DEFAULT_SCHEMA, self.name

    @property
    def location(self) -> str:
        """Where the table is, for people: the file name, or schema.table of a database."""
        if self.is_database_table:
            return ".".join(self.schema_and_table)
        return self.name

    @property
    def row_count(self) -> int | None:
        counts = [column.row_count for column in self.columns if column.row_count]
        return max(counts) if counts else None


@dataclass
class DatabaseInfo:
    """A database a dataset's tables live in (``dg:DatabaseConnection``)."""

    database_id: str
    # The database name, e.g. ds_mathe
    name: str
    # postgresql://host:port/db, without credentials
    url: str | None


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _data_type(value: Any) -> str | None:
    if isinstance(value, list):
        value = next((item for item in value if isinstance(item, str)), None)
    if isinstance(value, str) and value:
        return value.split(":")[-1]
    return None


def _column(field_: dict[str, Any]) -> ColumnInfo | None:
    name = _text(field_.get("name")) or _text(field_.get("column"))
    if name is None:
        return None
    stats = field_.get("statistics") if isinstance(field_.get("statistics"), dict) else {}
    samples: list[str] = []
    for sample in field_.get("sample") or []:
        if sample is None:
            continue
        text = str(sample)
        if len(text) > MAX_SAMPLE_CHARS:
            text = text[:MAX_SAMPLE_CHARS] + "…"
        if text not in samples:
            samples.append(text)
        if len(samples) == MAX_SAMPLES:
            break
    return ColumnInfo(
        name=name,
        data_type=_data_type(field_.get("dataType")),
        samples=samples,
        unique_count=stats.get("uniqueCount"),
        row_count=stats.get("rowCount"),
        minimum=stats.get("min"),
        maximum=stats.get("max"),
    )


def _source_file(field_: dict[str, Any]) -> str | None:
    source = field_.get("source")
    if not isinstance(source, dict):
        return None
    file_object = source.get("fileObject")
    if isinstance(file_object, dict):
        return _text(file_object.get("@id"))
    return None


def profile_files(profile: dict[str, Any]) -> list[FileInfo]:
    """The profile's files, with the columns and document summaries found for them."""
    files: dict[str, FileInfo] = {}
    for entry in profile.get("distribution") or []:
        if not isinstance(entry, dict) or "FileObject" not in str(entry.get("@type", "")):
            continue
        file_id = _text(entry.get("@id"))
        if file_id is None:
            continue
        contained_in = entry.get("containedIn")
        database_id = None
        if isinstance(contained_in, dict) and _text(entry.get("encodingFormat")) == "text/sql":
            database_id = _text(contained_in.get("@id"))
        files[file_id] = FileInfo(
            file_id=file_id,
            name=_text(entry.get("name")) or file_id,
            encoding_format=_text(entry.get("encodingFormat")),
            content_url=_text(entry.get("contentUrl")),
            size=_text(str(entry["contentSize"])) if entry.get("contentSize") else None,
            database_id=database_id,
        )
    by_name = {info.name: info for info in files.values()}
    only_file = next(iter(files.values())) if len(files) == 1 else None

    for record_set in profile.get("recordSet") or []:
        if not isinstance(record_set, dict):
            continue
        fields = [f for f in record_set.get("field") or [] if isinstance(f, dict)]
        if not fields:
            document = by_name.get(_text(record_set.get("name")) or "")
            if document is not None:
                document.summary = _text(record_set.get("summary"))
                document.keywords = [
                    str(k) for k in record_set.get("keywords") or [] if isinstance(k, str)
                ]
            continue
        for field_ in fields:
            target = files.get(_source_file(field_) or "") or only_file
            column = _column(field_)
            if target is None or column is None:
                continue
            if all(existing.name != column.name for existing in target.columns):
                target.columns.append(column)
    return list(files.values())


def profile_databases(profile: dict[str, Any]) -> dict[str, DatabaseInfo]:
    """The profile's databases, by the @id their tables point to."""
    databases: dict[str, DatabaseInfo] = {}
    for entry in profile.get("distribution") or []:
        if not isinstance(entry, dict) or "DatabaseConnection" not in str(entry.get("@type", "")):
            continue
        database_id = _text(entry.get("@id"))
        if database_id is None:
            continue
        url = _text(entry.get("contentUrl"))
        name = _text(entry.get("name")) or (url.rsplit("/", 1)[-1] if url else database_id)
        databases[database_id] = DatabaseInfo(database_id=database_id, name=name, url=url)
    return databases


def find_file(profile: dict[str, Any], file_ref: str) -> FileInfo | None:
    """A file of the profile by its FileObject id, or else by its exact name."""
    files = profile_files(profile)
    for info in files:
        if info.file_id == file_ref:
            return info
    for info in files:
        if info.name == file_ref:
            return info
    return None


def _format_value(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _describe_column(column: ColumnInfo) -> str:
    parts = [column.data_type or "unknown type"]
    if column.unique_count is not None:
        parts.append(f"{column.unique_count} distinct")
    if column.minimum is not None and column.maximum is not None:
        parts.append(f"min {_format_value(column.minimum)}, max {_format_value(column.maximum)}")
    if column.samples:
        parts.append("e.g. " + ", ".join(column.samples))
    return f'    "{column.name}" ({"; ".join(parts)})'


def only_tables(profile: dict[str, Any]) -> list[FileInfo]:
    """The dataset's tables when it has nothing else (no text or other files), else [].

    Such a dataset is not for text_qa: a search in it returns only the few rows most similar
    to the question, never the whole table.
    """
    files = profile_files(profile)
    tables = [info for info in files if info.table_format]
    return tables if tables and len(tables) == len(files) else []


def summarize_profile(dataset_id: UUID | str, profile: dict[str, Any]) -> str:
    """What the agent is told about one dataset: description, tables (files and
    database tables) and their columns, and other files."""
    name = _text(profile.get("name")) or "Unnamed dataset"
    lines = [f"## Dataset: {name}", f"dataset_id: {dataset_id}"]
    description = _text(profile.get("description"))
    if description:
        if len(description) > MAX_DESCRIPTION_CHARS:
            description = description[:MAX_DESCRIPTION_CHARS] + "…"
        lines.append(f"Description: {' '.join(description.split())}")

    files = profile_files(profile)
    tables = [info for info in files if info.table_format]
    others = [info for info in files if not info.table_format]
    databases = profile_databases(profile)

    if tables:
        lines.append("Tables (use tabular_qa with the dataset_id and the table ids it needs):")
        for database in databases.values():
            count = sum(1 for info in tables if info.database_id == database.database_id)
            if count:
                lines.append(f"Database {database.name}: {count} tables")
        detailed = len(tables) <= MAX_DETAILED_TABLES
        seen_columns: dict[frozenset[str], str] = {}
        for info in tables[:MAX_TABLES]:
            if info.is_database_table:
                details = [
                    f"table {info.location} of database {databases[info.database_id].name}"
                    if info.database_id in databases
                    else f"table {info.location}"
                ]
            else:
                details = [f"file {info.name}", info.encoding_format or "", info.size or ""]
            if info.row_count:
                details.append(f"{info.row_count} rows")
            about = ", ".join(d for d in details if d)
            heading = f"- table id {info.file_id}: {about}"
            # Files split by city, year … share their columns: list them once
            column_set = frozenset(column.name for column in info.columns)
            if column_set and column_set in seen_columns:
                lines.append(f"{heading}, same columns as {seen_columns[column_set]}")
                continue
            seen_columns[column_set] = info.location
            if not detailed:
                names = ", ".join(
                    f"{c.name} ({c.data_type})" if c.data_type else c.name
                    for c in info.columns[:MAX_COLUMNS]
                )
                more = len(info.columns) - MAX_COLUMNS
                lines.append(f"{heading}; columns: {names}" + (f" … +{more}" if more > 0 else ""))
                continue
            lines.append(f"{heading}, columns:")
            for column in info.columns[:MAX_COLUMNS]:
                lines.append(_describe_column(column))
            if len(info.columns) > MAX_COLUMNS:
                lines.append(f"    … and {len(info.columns) - MAX_COLUMNS} more columns")
        if len(tables) > MAX_TABLES:
            lines.append(f"- … and {len(tables) - MAX_TABLES} more tables")
    else:
        lines.append("No tables: its text is searched and read with text_qa.")

    if others:
        formats = Counter(info.encoding_format or "unknown format" for info in others)
        counts = ", ".join(f"{count} × {fmt}" for fmt, count in formats.most_common())
        lines.append(f"Other files (text; searched and read with text_qa): {counts}")
    return "\n".join(lines)
