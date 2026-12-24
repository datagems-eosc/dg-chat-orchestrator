"""The steps in the response: values as JSON, names for ids, and the whole endpoint."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from chat_orchestrator.main import create_app
from chat_orchestrator.qa.results import ResultStore
from chat_orchestrator.steps import json_value, table_output, tool_step

from .conftest import (
    DAILY_FILE,
    STATIONS_FILE,
    WEATHER,
    FakeCdd,
    FakeDmm,
    ScriptedLLM,
    make_settings,
    sql_reply,
    tool_call,
    weather_profile,
    write_weather_files,
)

PROFILES = {UUID(WEATHER): weather_profile()}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (float("nan"), None),
        (float("inf"), None),
        (pd.NaT, None),
        (np.int64(3), 3),
        (np.float64(1.5), 1.5),
        (np.bool_(True), True),
        (Decimal("2.5"), 2.5),
        (date(2023, 8, 30), "2023-08-30"),
        (datetime(2023, 8, 30, 12), "2023-08-30T12:00:00"),
        (pd.Timestamp("2023-08-30 12:00"), "2023-08-30T12:00:00"),
        ([1, 2], "[1, 2]"),
        ("x" * 300, "x" * 200 + "…"),
    ],
)
def test_json_value(value, expected):
    assert json_value(value) == expected


def test_a_long_result_shows_its_first_rows_and_its_full_size(tmp_path):
    results = ResultStore(tmp_path)
    output = table_output(results.add(pd.DataFrame({"n": range(50)}), "test"), "SELECT n")
    results.close()

    assert output.row_count == 50
    assert output.rows == [[n] for n in range(20)]


def test_an_unknown_dataset_is_shown_as_given_and_tables_are_left_out():
    step = tool_step(
        1, "tabular_qa", {"dataset_id": "nope", "tables": "t9", "search_each": "x"}, PROFILES
    )

    assert step.input == {"dataset": "nope", "searchEach": "x"}


def test_the_endpoint_returns_the_steps_of_a_real_query(tmp_path):
    write_weather_files(tmp_path / "data")
    sql = (
        "SELECT s.city, d.date, d.t_max, NULL AS note FROM daily d "
        "JOIN stations s USING (station_id) ORDER BY d.t_max DESC LIMIT 1"
    )
    call = tool_call(
        "tabular_qa",
        {"question": "hottest", "dataset_id": WEATHER, "tables": [STATIONS_FILE, DAILY_FILE]},
    )
    llm = ScriptedLLM(["1. Query the tables.", call, sql_reply(sql), "**PATRAS**"])
    settings = make_settings(data_root=str(tmp_path / "data"), table_work_dir=str(tmp_path / "w"))
    app = create_app(
        settings=settings,
        llm=llm,
        dmm=FakeDmm({WEATHER: weather_profile()}),
        passage_search=FakeCdd(),
    )
    with TestClient(app) as client:
        response = client.post("/api/v1/answer", json={"question": "q", "datasetIds": [WEATHER]})

    assert response.status_code == 200
    assert response.json()["steps"] == [
        {
            "step": 1,
            "type": "plan",
            "status": "ok",
            "title": "Planned the answer",
            "plan": "1. Query the tables.",
        },
        {
            "step": 2,
            "type": "tool",
            "status": "ok",
            "title": 'Queried tables in "Weather stations"',
            "summary": "1 row",
            "tool": "tabular_qa",
            "input": {
                "question": "hottest",
                "dataset": "Weather stations",
            },
            "output": {
                "resultName": "r1",
                "sql": sql,
                "rowCount": 1,
                "columns": ["city", "date", "t_max", "note"],
                "rows": [["PATRAS", "2023-07-02", 36.5, None]],
            },
        },
        {
            "step": 3,
            "type": "answer",
            "status": "ok",
            "title": "Wrote the answer",
            "summary": "Finished normally",
        },
    ]
