"""Errors of the question-answering parts. Each becomes a message the agent reads."""


class QAError(Exception):
    """Base class: something text_qa or tabular_qa could not do."""


class TableError(QAError):
    """The file cannot be used as a table: not found, not readable, too large."""


class CodeRefused(QAError):
    """A query the LLM wrote is not allowed to run (see ``tabular/executor.py``)."""


class ResultError(QAError):
    """An earlier result that does not exist, a bad ``inputs`` argument, or too many
    results kept."""
