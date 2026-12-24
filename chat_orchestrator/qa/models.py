"""What the question-answering parts return."""

from dataclasses import dataclass, field
from uuid import UUID

import pandas as pd

from chat_orchestrator.qa.results import StoredResult


@dataclass
class QueryOutcome:
    """What tabular_qa's query produced: the query that ran last and its rows."""

    ok: bool
    sql: str
    value: pd.DataFrame | None = None
    # The query had more rows than are kept; the rest were not fetched
    cut: bool = False
    error: str = ""


@dataclass
class TabularAnswer:
    ok: bool
    # The report the agent reads
    content: str
    # The profile ids of the tables used
    table_ids: list[str] = field(default_factory=list)
    # The databases (not files) the tables came from
    databases: list[str] = field(default_factory=list)
    # The query that ran
    sql: str | None = None
    # The saved result, when the answer succeeded
    result: StoredResult | None = None
    # When it failed: why, without the raw error (shown in the response's steps)
    error: str | None = None


@dataclass
class TextAnswer:
    ok: bool
    found: bool
    # The answer and the passages it used, as the agent reads them
    content: str
    # For the steps: the answer alone, and the passages it cites (number, text)
    answer: str = ""
    cited: list[tuple[int, str]] = field(default_factory=list)
    # (dataset id, object id) of each passage the answer relied on
    sources: list[tuple[UUID, str | None]] = field(default_factory=list)
    # Passages the search for the question returned (all searches, without duplicates)
    passages_found: int = 0
    # Searches sent to cross-dataset discovery, and how many of them failed
    searches: int = 1
    failed_searches: int = 0
