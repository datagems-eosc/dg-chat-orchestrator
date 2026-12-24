"""Questions on ERA5-Land alone go to in-dataset discovery (IDD); any other selection
goes to the agent."""

import httpx
import pytest
from fastapi.testclient import TestClient

from chat_orchestrator.auth import TokenVerifier
from chat_orchestrator.clients import IddClient, IddError, IddTimeout
from chat_orchestrator.era5land import is_era5land
from chat_orchestrator.in_data_explore import from_idd
from chat_orchestrator.main import create_app

from .conftest import DATASET_A, FakeCdd, FakeDmm, FakeGateway, FakeLLM, make_settings
from .test_auth import AUDIENCE, ISSUER, FakeJWKS, make_token

ERA5 = "21fa1440-4804-4650-8ad0-924b31d3d95b"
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
                "@id": "db-1",
                "name": database,
                "contentUrl": f"postgresql://db.test:5432/{database}",
            },
            {
                "@type": "cr:FileObject",
                "@id": "t-1",
                "name": "meteo_tmean",
                "encodingFormat": "text/sql",
                "contentUrl": f"{database}.public.meteo_tmean",
                "containedIn": {"@id": "db-1"},
            },
        ],
    }


class FakeIdd:
    """Stands in for IddClient: records the questions and returns ``result``."""

    def __init__(self, result: dict | None = None):
        self.result = IDD_RESULT if result is None else result
        self.error: IddError | None = None
        self.calls: list[dict] = []

    async def explore(self, question, token) -> dict:
        self.calls.append({"question": question, "token": token})
        if self.error is not None:
            raise self.error
        return self.result

    async def ping(self) -> str:
        return "IDD is running (version: test)"

    async def aclose(self) -> None:
        pass


def idd_error(status: int, code: str, message: str = "m") -> IddError:
    cause = {
        "statusCode": status,
        "source": "in-dataset-discovery",
        "code": code,
        "visibility": "user",
        "message": message,
    }
    return IddError(f"IDD answered HTTP {status}", status_code=status, causes=[cause])


def make(idd: FakeIdd | None, llm: FakeLLM | None = None, dmm: FakeDmm | None = None):
    dmm = dmm or FakeDmm({ERA5: era5_profile(), DATASET_A: {"name": "Athens weather"}})
    app = create_app(
        settings=make_settings(), llm=llm or FakeLLM(), dmm=dmm, passage_search=FakeCdd(), idd=idd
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


def test_era5land_alone_is_answered_by_idd_as_the_gateway_builds_it():
    idd, llm = FakeIdd(), FakeLLM()
    with make(idd, llm) as client:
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
    assert idd.calls == [{"question": QUESTION, "token": None}]
    assert llm.calls == []  # the agent did not run


def test_the_response_is_what_the_gateway_returns_for_the_same_idd_answer():
    # IDD's GET /explore and the Gateway's in-data-explore `result`, both from dev on
    # 2026-12-24 for the same question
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
    with make(FakeIdd(idd_answer)) as client:
        response = ask(client, [ERA5])

    body = response.json()
    body.pop("steps")  # the only field the Gateway's model does not have
    assert body == gateway_result


def test_an_era5land_answer_has_one_step_without_the_rows():
    with make(FakeIdd()) as client:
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
    idd, llm = FakeIdd(), FakeLLM()
    with make(idd, llm) as client:
        response = ask(client, dataset_ids)

    assert response.status_code == 200
    assert markdown(response) == "ok"  # the fake model's answer
    [entry] = entries(response)
    assert entry["process"] == {"kind": 0, "kindName": "None"}
    assert "data" not in response.json()
    assert idd.calls == []
    assert llm.calls


def test_without_idd_configured_era5land_goes_to_the_agent():
    llm = FakeLLM()
    with make(None, llm) as client:
        response = ask(client, [ERA5])

    assert markdown(response) == "ok"
    assert llm.calls


def test_a_profile_that_cannot_be_read_goes_to_the_agent_which_reports_it():
    idd = FakeIdd()
    with make(idd, dmm=FakeDmm({})) as client:
        response = ask(client, [ERA5])

    assert idd.calls == []
    assert response.status_code == 424  # the agent's NO_DATASET_READABLE
    assert response.json()["code"] == "NO_DATASET_READABLE"


def test_a_question_idd_cannot_answer_is_a_failed_entry_with_its_message():
    idd = FakeIdd()
    idd.error = idd_error(400, "QUESTION_UNANSWERABLE", "The question cannot be answered.")
    with make(idd) as client:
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
    idd = FakeIdd(
        {"sql_query": SQL, "sql_results": {"status": "error", "message": "no rows", "data": []}}
    )
    with make(idd) as client:
        response = ask(client, [ERA5])

    [entry] = entries(response)
    assert entry["status"] == 1
    assert entry["process"]["sql"] == {"query": SQL}
    assert entry["result"] == {"kind": 0, "kindName": "None", "message": "no rows"}


def test_an_idd_failure_is_a_424_with_its_error_in_causes():
    idd = FakeIdd()
    idd.error = idd_error(503, "UPSTREAM_UNAVAILABLE", "The language model is unavailable.")
    with make(idd) as client:
        response = ask(client, [ERA5])

    assert response.status_code == 424
    body = response.json()
    assert (body["code"], body["visibility"]) == ("IDD_ERROR", "system")
    assert body["causes"][0]["code"] == "UPSTREAM_UNAVAILABLE"
    assert body["causes"][0]["statusCode"] == 503


def test_a_token_idd_rejects_is_a_401():
    idd = FakeIdd()
    idd.error = idd_error(401, "UNAUTHORIZED")
    with make(idd) as client:
        response = ask(client, [ERA5])

    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHORIZED"


def test_an_idd_timeout_is_a_504():
    idd = FakeIdd()
    idd.error = IddTimeout("timed out")
    with make(idd) as client:
        response = ask(client, [ERA5])

    assert response.status_code == 504
    assert response.json()["code"] == "ANSWER_TIMEOUT"


def test_era5land_left_alone_by_the_grant_check_goes_to_idd_and_reports_the_other():
    idd = FakeIdd()
    dmm = FakeDmm({ERA5: era5_profile(), DATASET_A: {"name": "Athens weather"}})
    gateway = FakeGateway({ERA5: ["dg_ds-search"], DATASET_A: ["dg_ds-browse"]})
    app = create_app(
        settings=make_settings(enable_auth=True, oidc_issuer=ISSUER),
        llm=FakeLLM(),
        dmm=dmm,
        passage_search=FakeCdd(),
        gateway=gateway,
        idd=idd,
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
    assert idd.calls == [{"question": QUESTION, "token": token}]


def test_health_reports_idd_when_configured():
    with make(FakeIdd()) as client:
        report = client.get("/monitoring/health-check").json()
    assert report["idd"] == {"status": "healthy", "message": "IDD is running (version: test)"}

    with make(None) as client:
        assert "idd" not in client.get("/monitoring/health-check").json()


def test_is_era5land_reads_the_database_name():
    assert is_era5land(era5_profile(), "ds_era5_land")
    assert is_era5land(era5_profile("DS_ERA5_LAND"), "ds_era5_land")
    assert not is_era5land(era5_profile("ds_weather_stream"), "ds_era5_land")
    assert not is_era5land({"name": "files only", "distribution": []}, "ds_era5_land")


def test_every_idd_row_is_returned():
    rows = [{"day": i, "t": i / 2} for i in range(600)]
    result = {"sql_query": "SELECT 1", "sql_results": {"status": "success", "data": rows}}
    table = from_idd(result, "q", "Era5land").entries[0].result.table
    assert [c.name for c in table.columns] == ["day", "t"]
    assert len(table.rows) == 600 and table.rows[-1].row_number == 599


# IddClient against a stand-in IDD


def make_idd(handler) -> IddClient:
    transport = httpx.MockTransport(handler)
    return IddClient("https://idd.test/in-dataset-discovery", transport=transport)


@pytest.mark.anyio
async def test_client_sends_the_question_and_the_callers_token():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json=IDD_RESULT)

    result = await make_idd(handler).explore("rain in Bern?", "tok")

    assert result == IDD_RESULT
    assert seen["url"] == "https://idd.test/in-dataset-discovery/explore?question=rain+in+Bern%3F"
    assert seen["auth"] == "Bearer tok"


@pytest.mark.anyio
async def test_client_forwards_idds_error_object():
    body = {
        "source": "in-dataset-discovery",
        "code": "QUESTION_UNANSWERABLE",
        "visibility": "user",
        "message": "The question cannot be answered from this dataset.",
    }
    client = make_idd(lambda request: httpx.Response(400, json=body))

    with pytest.raises(IddError) as raised:
        await client.explore("q", "tok")

    assert raised.value.status_code == 400
    assert raised.value.code == "QUESTION_UNANSWERABLE"


@pytest.mark.anyio
async def test_client_timeout_and_unreachable():
    def timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    def refused(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(IddTimeout):
        await make_idd(timeout).explore("q", None)
    with pytest.raises(IddError) as raised:
        await make_idd(refused).explore("q", None)
    assert raised.value.status_code is None
    assert raised.value.causes[0]["code"] == "UPSTREAM_ERROR"
