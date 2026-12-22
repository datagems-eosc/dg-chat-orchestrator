"""tabular_qa: answers over the tables of a dataset (files or database tables), with SQL.

- ``tabular_qa``: ``TabularQA`` opens the tables the question needs, has the LLM write a
  DuckDB SELECT over them (one retry with the error), and saves the answer as a named
  result
- ``executor``: the one place that runs the generated SQL, read-only
- ``store``: a dataset's files and database tables, and the request's earlier results,
  attached read-only under short names; ``TableSession`` holds one request's tables and
  deletes them when closed
"""

from chat_orchestrator.qa.tabular.store import (
    DatabaseAccess,
    Table,
    TableSession,
    TableStore,
    Workspace,
)
from chat_orchestrator.qa.tabular.tabular_qa import TabularQA

__all__ = ["DatabaseAccess", "Table", "TableSession", "TableStore", "TabularQA", "Workspace"]
