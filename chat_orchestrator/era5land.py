"""Questions on the ERA5-Land dataset alone go to in-dataset discovery (IDD).

IDD (ZHAW) has a pipeline built for ERA5-Land: it turns the places in the question
into grid coordinates and writes SQL for that database. When ERA5-Land is the only
dataset of a question, the answer endpoint calls it instead of the agent, and turns
its result into the usual response: a ``markdown`` output with the rows it found and
the SQL it ran. Any other selection, with or without ERA5-Land, goes to the agent.

A dataset is ERA5-Land when its profile names the ERA5-Land database
(``ERA5LAND_DATABASE``, ``ds_era5_land`` by default). There are several copies of the
dataset, and they all name that database.
"""

from typing import Any

from chat_orchestrator.profiles import profile_databases
from chat_orchestrator.qa.formatting import format_rows

MAX_ROWS = 50
CANNOT_ANSWER = "The {name} data cannot answer this question."


def is_era5land(profile: dict[str, Any], database: str) -> bool:
    """True when the dataset's tables live in the ERA5-Land database (Croissant profile)."""
    wanted = database.strip().lower()
    names = {info.name.strip().lower() for info in profile_databases(profile).values()}
    return bool(wanted) and wanted in names


def explore_succeeded(result: dict[str, Any]) -> bool:
    """True when IDD ran a query: it can also answer 200 with an error status."""
    sql_results = result.get("sql_results")
    return (
        result.get("status") != "error"
        and isinstance(result.get("sql_query"), str)
        and bool(result["sql_query"].strip())
        and isinstance(sql_results, dict)
        and sql_results.get("status") == "success"
        and isinstance(sql_results.get("data"), list)
    )


def explore_markdown(result: dict[str, Any], dataset_name: str) -> str:
    """IDD's result as the Markdown answer: the rows, then the SQL that found them."""
    if not explore_succeeded(result):
        return CANNOT_ANSWER.format(name=dataset_name)
    data = [row for row in result["sql_results"]["data"] if isinstance(row, dict)]
    columns: list[str] = []
    for row in data:
        columns.extend(key for key in row if key not in columns)
    rows = [tuple(row.get(column) for column in columns) for row in data[:MAX_ROWS]]
    table = format_rows(columns, rows, truncated=len(data) > MAX_ROWS)
    sql = result["sql_query"].strip().replace("```", "")
    return f"{table}\n\nThe query on the {dataset_name} database:\n\n```sql\n{sql}\n```"
