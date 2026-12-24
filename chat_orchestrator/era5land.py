"""Questions on the ERA5-Land dataset alone go to in-dataset discovery (IDD), through DMM.

IDD (ZHAW) has a pipeline built for ERA5-Land: it turns the places in the question
into grid coordinates and writes SQL for that database. When ERA5-Land is the only
dataset of a question, the answer endpoint sends DMM an Analytical Pattern (AP) for it
instead of running the agent, as the platform runs IDD:

- DMM ``POST /api/v1/in-dataset-discovery/explore`` sends the AP to IDD's
  ``explore4ap``. IDD checks the caller's grant on the dataset, writes the SQL for the
  database the AP names (the dataset's own ``dg:DatabaseConnection``) and runs it;
- DMM then runs the SQL itself, stores the result and the executed AP in its AP log,
  and returns IDD's answer (``metadata``, with the fields of IDD's ``GET /explore``).

The answer is returned as the Gateway's ``InDataExplore`` (see ``in_data_explore.py``):
the SQL and the rows. Any other selection, with or without ERA5-Land, goes to the agent.

A dataset is ERA5-Land when its profile names the ERA5-Land database
(``ERA5LAND_DATABASE``, ``ds_era5_land`` by default). There are several copies of the
dataset, and they all name that database.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from chat_orchestrator.profiles import profile_databases

# The User node of an AP when the caller has no usable id (authentication off)
_ANONYMOUS = uuid.uuid5(uuid.NAMESPACE_URL, "dg-chat-orchestrator:anonymous")


def era5land_connection(profile: dict[str, Any], database: str) -> str | None:
    """The id of the profile's connection to the ERA5-Land database, if it has one
    (Croissant profile)."""
    wanted = database.strip().lower()
    if not wanted:
        return None
    for database_id, info in profile_databases(profile).items():
        if info.name.strip().lower() == wanted:
            return database_id
    return None


def user_node_id(claims: dict[str, Any] | None) -> str:
    """The AP's User node: the caller's Keycloak id (``sub``), which DMM's AP log
    searches by (``userId``)."""
    sub = str((claims or {}).get("sub") or "")
    try:
        return str(uuid.UUID(sub))
    except ValueError:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, sub) if sub else _ANONYMOUS)


def era5land_ap(question: str, dataset_id: str, connection_id: str, user_id: str) -> dict[str, Any]:
    """The AP for one question: User, Task, the AP, its NLQ operator on the dataset's
    database, and the SQL operator and output file that IDD and DMM fill in.

    Every node but the user, the dataset and its connection gets a new id: DMM's AP
    log refuses an AP whose Task, AP or operator ids it already holds. The Task is
    linked to the AP with ``is_accomplished_by``, the edge the AP log reads.
    """
    now = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    task, pattern, nlq, sql, output = (str(uuid.uuid4()) for _ in range(5))
    nodes = [
        {"id": user_id, "labels": ["User"], "properties": {}},
        {
            "id": task,
            "labels": ["Task"],
            "properties": {"name": "Answer a question", "description": question, "startTime": now},
        },
        {
            "id": pattern,
            "labels": ["Analytical_Pattern"],
            "properties": {
                "name": "In-dataset discovery on ERA5-Land",
                "description": "Answer a weather question with in-dataset discovery",
                "startTime": now,
            },
        },
        {
            "id": nlq,
            "labels": ["Query_Operator", "NLQ_Operator"],
            "properties": {
                "name": "Text-to-SQL",
                "description": "Translate text to SQL",
                "process": "In-Dataset Discovery",
                "query": question,
                "startTime": now,
            },
        },
        {"id": sql, "labels": ["Query_Operator", "SQL_Operator"]},
        {"id": dataset_id, "labels": ["sc:Dataset"]},
        {"id": connection_id, "labels": ["dg:DatabaseConnection", "RelationalDatabase"]},
        {"id": output, "labels": ["cr:FileObject", "Data"]},
    ]
    edges = [
        (user_id, "request", task),
        (task, "is_accomplished_by", pattern),
        (pattern, "consist_of", nlq),
        (dataset_id, "distribution", connection_id),
        (connection_id, "input", nlq),
        (sql, "output", output),
        (sql, "follows", nlq),
    ]
    return {
        "nodes": nodes,
        "edges": [{"from": a, "labels": [label], "to": b} for a, label, b in edges],
    }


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
