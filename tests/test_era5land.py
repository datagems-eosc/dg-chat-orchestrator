"""Questions on ERA5-Land alone go to in-dataset discovery (IDD) as an AP through DMM;
any other selection goes to the agent."""

import json
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from chat_orchestrator.auth import TokenVerifier
from chat_orchestrator.clients import DmmClient, DmmError, DmmTimeout
from chat_orchestrator.era5land import era5land_ap, era5land_connection, user_node_id
from chat_orchestrator.in_data_explore import from_idd
from chat_orchestrator.main import create_app

from .conftest import DATASET_A, FakeCdd, FakeDmm, FakeGateway, FakeLLM, make_settings
from .test_auth import AUDIENCE, ISSUER, FakeJWKS, make_token

ERA5 = "21fa1440-4804-4650-8ad0-924b31d3d95b"
CONNECTION = "d979d3b3-a961-4bab-8e25-3bc073bc10e4"
QUESTION = "What was the average mean temperature in Zurich in 2020?"
SQL = "SELECT AVG(tmean) - 273.15 AS avg_tmean_celsius FROM meteo_tmean WHERE ..."
IDD_RESULT = {
    "status": "success",
    "message": "Successfully generated SQL query on the first attempt.",
    "question": QUESTION,
    "sql_query": SQL,
    "sql_results": {"status": "success", "data": [{"avg_tmean_celsius": 10.440176525011736}]},
    "inference_time_s": 23.9,
    "db_fetch_time_s": 0.3,
}


def era5_profile(database: str = "ds_era5_land") -> dict:
    return {
        "name": "Era5land",
        "distribution": [
            {
                "@type": "dg:DatabaseConnection",
                "@id": CONNECTION,
                "name": database,
                "contentUrl": f"postgresql://db.test:5432/{database}",
            },
            {
                "@type": "cr:FileObject",
                "@id": "t-1",
                "name": "meteo_tmean",
                "encodingFormat": "text/sql",
                "contentUrl": f"{database}.public.meteo_tmean",
                "containedIn": {"@id": CONNECTION},
            },
        ],
    }


class FakeEra5Dmm(FakeDmm):
    """FakeDmm that also runs in-dataset discovery APs: records them and returns
    ``result`` as IDD's ``metadata``."""

    def __init__(self, result: dict | None = None, profiles: dict | None = None):
        super().__init__(
            {ERA5: era5_profile(), DATASET_A: {"name": "Athens weather"}}
            if profiles is None
            else profiles
        )
        self.result = IDD_RESULT if result is None else result
        self.explore_error: DmmError | None = None
        self.query_error: str | None = None
        self.explored: list[dict] = []

    async def explore_in_dataset(self, ap, token, *, timeout) -> dict:
        self.explored.append({"ap": ap, "token": token, "timeout": timeout})
        if self.explore_error is not None:
            raise self.explore_error
        content = {"ap": ap, "metadata": self.result}
        if self.query_error:
            content["query_error"] = self.query_error
        return content


def dmm_error(status: int, idd_status: int, code: str, message: str = "m") -> DmmError:
    """DMM's error for a call to IDD that failed: its own entry, then IDD's error."""
    causes = [
        {
            "statusCode": status,
            "source": "data-model-management",
            "code": status,
            "visibility": "system",
            "message": "In-Dataset Discovery (explore) refused the request.",
        },
        {
            "statusCode": idd_status,
            "source": "in-dataset-discovery",
            "code": code,
            "visibility": "user",
            "message": message,
        },
    ]
    return DmmError(f"DMM answered HTTP {status}", status_code=status, causes=causes)


def make(dmm: FakeDmm | None = None, llm: FakeLLM | None = None, **settings):
    app = create_app(
        settings=make_settings(**settings),
        llm=llm or FakeLLM(),
        dmm=dmm if dmm is not None else FakeEra5Dmm(),
        passage_search=FakeCdd(),
    )
    return TestClient(app)


def ask(client, dataset_ids, **headers):
    return client.post(
        "/api/v1/answer",
        json={"question": QUESTION, "datasetIds": dataset_ids},
        headers=headers,
    )


def entries(response) -> list[dict]:
    return response.json()["entries"]


def markdown(response) -> str:
    [entry] = [e for e in entries(response) if e["status"] == 0]
    assert (entry["result"]["kind"], entry["result"]["kindName"]) == (2, "Markdown")
    return entry["result"]["markdown"]


def nodes(ap: dict, label: str) -> list[dict]:
    return [node for node in ap["nodes"] if label in node["labels"]]


def test_era5land_alone_is_answered_through_dmm_as_the_gateway_builds_it():
    dmm, llm = FakeEra5Dmm(), FakeLLM()
    with make(dmm, llm) as client:
        response = ask(client, [ERA5])

    assert response.status_code == 200
    body = response.json()
    assert (body["question"], body["status"], body["statusName"]) == (QUESTION, 0, "Success")
    [entry] = body["entries"]
    assert entry["status"] == 0
    assert entry["process"] == {"kind": 1, "kindName": "Sql", "sql": {"query": SQL}}
    assert entry["result"] == {
        "kind": 1,
        "kindName": "Table",
        "table": {
            "columns": [{"columnNumber": 0, "name": "avg_tmean_celsius"}],
            "rows": [
                {
                    "rowNumber": 0,
                    "cells": [{"column": "avg_tmean_celsius", "value": 10.440176525011736}],
                }
            ],
        },
    }
    [call] = dmm.explored
    assert (call["token"], call["timeout"]) == (None, 180.0)
    [nlq] = nodes(call["ap"], "NLQ_Operator")
    assert nlq["properties"]["query"] == QUESTION
    assert [n["id"] for n in nodes(call["ap"], "sc:Dataset")] == [ERA5]
    assert [n["id"] for n in nodes(call["ap"], "RelationalDatabase")] == [CONNECTION]
    assert llm.calls == []  # the agent did not run


def test_the_response_is_what_the_gateway_returns_for_the_same_idd_answer():
    # IDD's answer (GET /explore; explore4ap's metadata has the same fields) and the
    # Gateway's in-data-explore `result`, both from dev on 2026-12-24 for the same
    # question
    idd_answer = {
        "question": QUESTION,
        "sql_pattern": None,
        "input_params": None,
        "reasoning": "dail;validator",
        "sql_query": SQL,
        "sql_results": {"status": "success", "data": [{"avg_tmean_celsius": 10.440176525011736}]},
        "inference_time_s": 23.872,
        "db_fetch_time_s": 0.336,
        "status": "success",
        "message": "Successfully generated SQL query on the first attempt.",
        "params": {"points": [{"lon": "8.5", "lat": "47.4"}]},
        "model_name": "Qwen3.8-Flash-Next",
        "output_params": None,
    }
    gateway_result = {
        "question": QUESTION,
        "data": {"InputParams": None},
        "status": 0,
        "statusName": "Success",
        "entries": [
            {
                "process": {
                    "kind": 1,
                    "sql": {"reasoning": "dail;validator", "query": SQL},
                    "kindName": "Sql",
                },
                "result": {
                    "kind": 1,
                    "table": {
                        "columns": [{"columnNumber": 0, "name": "avg_tmean_celsius"}],
                        "rows": [
                            {
                                "rowNumber": 0,
                                "cells": [
                                    {"column": "avg_tmean_celsius", "value": 10.440176525011736}
                                ],
                            }
                        ],
                    },
                    "kindName": "Table",
                },
                "status": 0,
                "statusName": "Success",
            }
        ],
    }
    with make(FakeEra5Dmm(idd_answer)) as client:
        response = ask(client, [ERA5])

    body = response.json()
    body.pop("steps")  # the only field the Gateway's model does not have
    assert body == gateway_result


def test_an_era5land_answer_has_one_step_without_the_rows():
    with make() as client:
        response = ask(client, [ERA5])

    assert response.json()["steps"] == [
        {
            "step": 1,
            "type": "tool",
            "status": "ok",
            "title": 'Queried "Era5land" with in-dataset discovery',
            "summary": "1 row",
            "tool": "in_dataset_discovery",
            "input": {"question": QUESTION},
            "output": {"sql": SQL, "rowCount": 1, "columns": ["avg_tmean_celsius"]},
        }
    ]


@pytest.mark.parametrize("dataset_ids", [[ERA5, DATASET_A], [DATASET_A]])
def test_any_other_selection_goes_to_the_agent(dataset_ids):
    dmm, llm = FakeEra5Dmm(), FakeLLM()
    with make(dmm, llm) as client:
        response = ask(client, dataset_ids)

    assert response.status_code == 200
    assert markdown(response) == "ok"  # the fake model's answer
    [entry] = entries(response)
    assert entry["process"] == {"kind": 0, "kindName": "None"}
    assert "data" not in response.json()
    assert dmm.explored == []
    assert llm.calls


def test_without_an_era5land_database_era5land_goes_to_the_agent():
    dmm, llm = FakeEra5Dmm(), FakeLLM()
    with make(dmm, llm, era5land_database="") as client:
        response = ask(client, [ERA5])

    assert markdown(response) == "ok"
    assert dmm.explored == []
    assert llm.calls


def test_a_profile_that_cannot_be_read_goes_to_the_agent_which_reports_it():
    dmm = FakeEra5Dmm(profiles={})
    with make(dmm) as client:
        response = ask(client, [ERA5])

    assert dmm.explored == []
    assert response.status_code == 424  # the agent's NO_DATASET_READABLE
    assert response.json()["code"] == "NO_DATASET_READABLE"


def test_a_question_idd_cannot_answer_is_a_failed_entry_with_its_message():
    dmm = FakeEra5Dmm()
    dmm.explore_error = dmm_error(
        424, 400, "QUESTION_UNANSWERABLE", "The question cannot be answered."
    )
    with make(dmm) as client:
        response = ask(client, [ERA5])

    assert response.status_code == 200
    body = response.json()
    assert (body["status"], body["statusName"]) == (1, "Error")
    [entry] = body["entries"]
    assert (entry["status"], entry["statusName"]) == (1, "Error")
    assert entry["result"] == {
        "kind": 0,
        "kindName": "None",
        "message": "The question cannot be answered.",
    }
    [step] = body["steps"]
    assert (step["status"], step["error"]) == ("failed", "The question cannot be answered.")
    assert "output" not in step


def test_an_idd_result_without_rows_is_a_failed_entry_with_the_sql():
    dmm = FakeEra5Dmm(
        {"sql_query": SQL, "sql_results": {"status": "error", "message": "no rows", "data": []}}
    )
    with make(dmm) as client:
        response = ask(client, [ERA5])

    [entry] = entries(response)
    assert entry["status"] == 1
    assert entry["process"]["sql"] == {"query": SQL}
    assert entry["result"] == {"kind": 0, "kindName": "None", "message": "no rows"}


def test_a_query_dmm_could_not_store_still_returns_idds_answer():
    dmm = FakeEra5Dmm()
    dmm.query_error = "Failed to execute query"
    with make(dmm) as client:
        response = ask(client, [ERA5])

    assert response.status_code == 200
    [entry] = entries(response)
    assert (entry["status"], entry["result"]["kind"]) == (0, 1)


def test_a_failure_is_a_424_with_dmms_and_idds_errors_in_causes():
    dmm = FakeEra5Dmm()
    dmm.explore_error = dmm_error(
        502, 503, "UPSTREAM_UNAVAILABLE", "The language model is unavailable."
    )
    with make(dmm) as client:
        response = ask(client, [ERA5])

    assert response.status_code == 424
    body = response.json()
    assert (body["code"], body["visibility"]) == ("IDD_ERROR", "system")
    assert [c["source"] for c in body["causes"]] == [
        "data-model-management",
        "in-dataset-discovery",
    ]
    assert body["causes"][1]["code"] == "UPSTREAM_UNAVAILABLE"


def test_a_token_dmm_rejects_is_a_401():
    dmm = FakeEra5Dmm()
    dmm.explore_error = DmmError("DMM answered HTTP 401", status_code=401)
    with make(dmm) as client:
        response = ask(client, [ERA5])

    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHORIZED"


def test_a_dmm_timeout_is_a_504():
    dmm = FakeEra5Dmm()
    dmm.explore_error = DmmTimeout("timed out")
    with make(dmm, era5land_timeout=42.0) as client:
        response = ask(client, [ERA5])

    assert response.status_code == 504
    assert response.json()["code"] == "ANSWER_TIMEOUT"
    assert dmm.explored[0]["timeout"] == 42.0


def test_era5land_left_alone_by_the_grant_check_goes_to_dmm_and_reports_the_other():
    dmm = FakeEra5Dmm()
    gateway = FakeGateway({ERA5: ["dg_ds-search"], DATASET_A: ["dg_ds-browse"]})
    app = create_app(
        settings=make_settings(enable_auth=True, oidc_issuer=ISSUER),
        llm=FakeLLM(),
        dmm=dmm,
        passage_search=FakeCdd(),
        gateway=gateway,
        token_verifier=TokenVerifier(ISSUER, audience=AUDIENCE, jwks_client=FakeJWKS()),
    )
    token = make_token()
    with TestClient(app) as client:
        response = ask(client, [ERA5, DATASET_A], Authorization=f"Bearer {token}")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == 0  # one entry succeeded
    denied, answered = body["entries"]
    assert denied["status"] == 1 and denied["error"]["code"] == "DATASET_NOT_ALLOWED"
    assert denied["result"]["message"].startswith("One of the selected datasets")
    assert answered["result"]["kind"] == 1
    assert len(body["steps"]) == 1  # kept when the failed entry is added
    [call] = dmm.explored
    assert call["token"] == token


def test_health_does_not_report_idd():
    with make() as client:
        report = client.get("/monitoring/health-check").json()
    assert set(report) >= {"scayle", "dmm", "cdd"}
    assert "idd" not in report


def test_era5land_connection_reads_the_database_name():
    assert era5land_connection(era5_profile(), "ds_era5_land") == CONNECTION
    assert era5land_connection(era5_profile("DS_ERA5_LAND"), "ds_era5_land") == CONNECTION
    assert era5land_connection(era5_profile("ds_weather_stream"), "ds_era5_land") is None
    assert era5land_connection({"name": "files only", "distribution": []}, "ds_era5_land") is None
    assert era5land_connection(era5_profile(), "") is None


def test_the_ap_is_one_question_on_the_datasets_database_with_new_ids():
    user = str(uuid.uuid4())
    first = era5land_ap(QUESTION, ERA5, CONNECTION, user)
    second = era5land_ap(QUESTION, ERA5, CONNECTION, user)

    labels = {node["labels"][-1]: node for node in first["nodes"]}
    assert set(labels) == {
        "User",
        "Task",
        "Analytical_Pattern",
        "NLQ_Operator",
        "SQL_Operator",
        "sc:Dataset",
        "RelationalDatabase",
        "Data",
    }
    assert labels["User"]["id"] == user
    assert labels["NLQ_Operator"]["properties"]["query"] == QUESTION
    assert labels["Task"]["properties"]["startTime"].endswith("Z")
    ids = {node["labels"][-1]: node["id"] for node in first["nodes"]}
    edges = {(e["from"], e["labels"][0], e["to"]) for e in first["edges"]}
    assert edges == {
        (user, "request", ids["Task"]),
        (ids["Task"], "is_accomplished_by", ids["Analytical_Pattern"]),
        (ids["Analytical_Pattern"], "consist_of", ids["NLQ_Operator"]),
        (ERA5, "distribution", CONNECTION),
        (CONNECTION, "input", ids["NLQ_Operator"]),
        (ids["SQL_Operator"], "output", ids["Data"]),
        (ids["SQL_Operator"], "follows", ids["NLQ_Operator"]),
    }
    # the AP log refuses a Task, AP or operator id it already holds
    again = {node["labels"][-1]: node["id"] for node in second["nodes"]}
    for label in ("Task", "Analytical_Pattern", "NLQ_Operator", "SQL_Operator", "Data"):
        assert ids[label] != again[label]


def test_the_user_node_is_the_callers_keycloak_id():
    sub = str(uuid.uuid4())
    assert user_node_id({"sub": sub}) == sub
    assert uuid.UUID(user_node_id({"sub": "service-account-x"}))
    assert user_node_id(None) == user_node_id({})  # authentication off


def test_every_idd_row_is_returned():
    rows = [{"day": i, "t": i / 2} for i in range(600)]
    result = {"sql_query": "SELECT 1", "sql_results": {"status": "success", "data": rows}}
    table = from_idd(result, "q", "Era5land").entries[0].result.table
    assert [c.name for c in table.columns] == ["day", "t"]
    assert len(table.rows) == 600 and table.rows[-1].row_number == 599


# DmmClient.explore_in_dataset against a stand-in DMM


def make_dmm(handler) -> DmmClient:
    return DmmClient("https://dmm.test/dmm", transport=httpx.MockTransport(handler))


@pytest.mark.anyio
async def test_client_posts_the_ap_with_the_callers_token():
    seen = {}
    ap = era5land_ap(QUESTION, ERA5, CONNECTION, str(uuid.uuid4()))

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(
            method=request.method,
            url=str(request.url),
            auth=request.headers.get("authorization"),
            body=json.loads(request.content),
        )
        return httpx.Response(
            200, json={"code": 200, "message": "ok", "content": {"ap": ap, "metadata": IDD_RESULT}}
        )

    content = await make_dmm(handler).explore_in_dataset(ap, "tok", timeout=10)

    assert content["metadata"] == IDD_RESULT
    assert seen["method"] == "POST"
    assert seen["url"] == "https://dmm.test/dmm/api/v1/in-dataset-discovery/explore"
    assert seen["auth"] == "Bearer tok"
    assert seen["body"] == {"ap": ap}


@pytest.mark.anyio
async def test_client_reads_a_207_as_idds_answer_with_the_query_error():
    body = {
        "code": 207,
        "message": "In-Dataset executed successfully, but query execution failed",
        "content": {"ap": {}, "metadata": IDD_RESULT, "query_error": "Failed to execute query"},
    }
    content = await make_dmm(lambda request: httpx.Response(207, json=body)).explore_in_dataset(
        {}, "tok", timeout=10
    )
    assert (content["metadata"], content["query_error"]) == (IDD_RESULT, "Failed to execute query")


@pytest.mark.anyio
async def test_client_forwards_dmms_error_with_idds_in_causes():
    body = {
        "code": 424,
        "error": "In-Dataset Discovery (explore) refused the request.",
        "source": "data-model-management",
        "visibility": "system",
        "message": "In-Dataset Discovery (explore) refused the request.",
        "causes": [
            {
                "statusCode": 400,
                "source": "in-dataset-discovery",
                "code": "QUESTION_UNANSWERABLE",
                "visibility": "user",
                "message": "The question cannot be answered from this dataset.",
            }
        ],
    }
    client = make_dmm(lambda request: httpx.Response(424, json=body))

    with pytest.raises(DmmError) as raised:
        await client.explore_in_dataset({}, "tok", timeout=10)

    assert raised.value.status_code == 424
    assert raised.value.cause_code("in-dataset-discovery") == "QUESTION_UNANSWERABLE"
    assert raised.value.cause_code("somewhere-else") is None


@pytest.mark.anyio
async def test_client_timeout_unreachable_and_unexpected_answers():
    def timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    def refused(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(DmmTimeout):
        await make_dmm(timeout).explore_in_dataset({}, None, timeout=1)
    with pytest.raises(DmmError) as raised:
        await make_dmm(refused).explore_in_dataset({}, None, timeout=1)
    assert raised.value.status_code is None
    assert raised.value.causes[0]["code"] == "UPSTREAM_ERROR"
    with pytest.raises(DmmError) as raised:
        await make_dmm(lambda r: httpx.Response(200, json={"code": 200})).explore_in_dataset(
            {}, None, timeout=1
        )
    assert raised.value.causes[0]["code"] == "UPSTREAM_ERROR"
