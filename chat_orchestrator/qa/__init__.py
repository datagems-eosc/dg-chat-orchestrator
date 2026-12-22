"""The question answering behind the agent's tools.

- ``text_qa``: answers from the passages cross-dataset discovery returned
- ``tabular``: answers over a table file of a dataset, with SQL
- ``results``: each request's saved results (r1, r2 …), which later steps use by name
- ``models``, ``exceptions``, ``prompts``, ``formatting``: what they share
"""

from chat_orchestrator.qa.exceptions import (
    CodeRefused,
    QAError,
    ResultError,
    TableError,
)
from chat_orchestrator.qa.results import ResultStore, StoredResult
from chat_orchestrator.qa.tabular import DatabaseAccess, TableSession, TableStore, TabularQA
from chat_orchestrator.qa.text_qa import TextQA

__all__ = [
    "TextQA",
    "CodeRefused",
    "QAError",
    "ResultError",
    "ResultStore",
    "StoredResult",
    "TableError",
    "DatabaseAccess",
    "TableSession",
    "TableStore",
    "TabularQA",
]
