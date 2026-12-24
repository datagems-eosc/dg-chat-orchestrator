"""Questions on the ERA5-Land dataset alone go to in-dataset discovery (IDD).

IDD (ZHAW) has a pipeline built for ERA5-Land: it turns the places in the question
into grid coordinates and writes SQL for that database. When ERA5-Land is the only
dataset of a question, the answer endpoint calls it instead of the agent, and returns
its result as the Gateway's ``InDataExplore`` (see ``in_data_explore.py``): the SQL
it ran and the rows it found. Any other selection, with or without ERA5-Land, goes to
the agent.

A dataset is ERA5-Land when its profile names the ERA5-Land database
(``ERA5LAND_DATABASE``, ``ds_era5_land`` by default). There are several copies of the
dataset, and they all name that database.
"""

from typing import Any

from chat_orchestrator.profiles import profile_databases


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
