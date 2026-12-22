"""Results as compact Markdown tables for the agent."""

import math
from typing import Any

MAX_CELL_CHARS = 200


def format_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        if math.isnan(value):
            return ""
        return f"{value:.6g}" if abs(value) < 1e15 else f"{value:.6e}"
    text = str(value).replace("\n", " ").replace("|", "\\|")
    return text if len(text) <= MAX_CELL_CHARS else text[:MAX_CELL_CHARS] + "…"


def format_rows(columns: list[str], rows: list[tuple[Any, ...]], truncated: bool) -> str:
    if not rows:
        return "The query returned no rows."
    header = "| " + " | ".join(format_cell(c) for c in columns) + " |"
    divider = "|" + "---|" * len(columns)
    body = ["| " + " | ".join(format_cell(v) for v in row) + " |" for row in rows]
    note = f"{len(rows)} row(s)" + (", more rows were cut off" if truncated else "")
    return "\n".join([note, header, divider, *body])
