"""Error responses in the DataGEMS common error format (dg-feature-tracking#9)."""

import httpx
import pytest
from fastapi.testclient import TestClient

from chat_orchestrator.clients import CddClient, CddError, DmmClient, DmmError
from chat_orchestrator.errors import upstream_causes
from chat_orchestrator.llm import ScayleError
from chat_orchestrator.main import CORRELATION_HEADER, create_app

from .conftest import DATASET_A, FakeCdd, FakeDmm, FakeLLM, make_settings

FIELDS = {"source", "code", "visibility", "message", "correlationId", "causes"}
COMMON = {
    "source": "data-model-management",
    "code": "DATASET_NOT_FOUND",
    "visibility": "user",
    "message": "The dataset does not exist.",
    "correlationId": "abc",
}


def answer(client, **headers):
    return client.post(
        "/api/v1/answer", json={"question": "q", "datasetIds": [DATASET_A]}, headers=headers
    )


def agent_client(llm) -> TestClient:
    app = create_app(
        settings=make_settings(),
        llm=llm,
        dmm=FakeDmm(),
        passage_search=FakeCdd(),
    )
    return TestClient(app, raise_server_exceptions=False)


def assert_common_format(response, status: int, code: str, visibility: str) -> dict:
    assert response.status_code == status
    assert response.headers["content-type"] == "application/json"
    body = response.json()
    assert FIELDS <= set(body)
    assert (body["source"], body["code"], body["visibility"]) == (
        "dg-chat-orchestrator",
        code,
        visibility,
    )
    assert body["correlationId"] == response.headers[CORRELATION_HEADER]
    return body


# Errors of the framework and of auth.py


def test_validation_errors_name_the_field_without_echoing_the_input(client):
    response = client.post("/api/v1/answer", json={"question": "secret question"})

    body = assert_common_format(response, 422, "VALIDATION_ERROR", "user")
    assert body["context"]["errors"] == [{"field": "datasetIds", "message": "Field required"}]
    assert "secret question" not in response.text


def test_unknown_routes_and_methods(client):
    assert_common_format(client.get("/nowhere"), 404, "NOT_FOUND", "system")
    assert_common_format(client.get("/api/v1/answer"), 405, "METHOD_NOT_ALLOWED", "system")


def test_missing_token_is_unauthorized(fake_llm, fake_dmm, fake_cdd):
    from .test_auth import call, make_client

    response = call(make_client(), None)

    body = assert_common_format(response, 401, "UNAUTHORIZED", "user")
    assert body["context"] == {"reason": "Missing bearer token"}
    assert response.headers["www-authenticate"] == "Bearer"


def test_an_unexpected_exception_is_a_generic_500():
    class BrokenDmm(FakeDmm):
        async def get_dataset(self, *args, **kwargs):
            raise RuntimeError("postgres://user:password@internal-host/db")

    app = create_app(
        settings=make_settings(), llm=FakeLLM(), dmm=BrokenDmm(), passage_search=FakeCdd()
    )
    client = TestClient(app, raise_server_exceptions=False)

    response = answer(client, **{CORRELATION_HEADER: "req-1"})

    body = assert_common_format(response, 500, "INTERNAL_ERROR", "system")
    assert body["correlationId"] == "req-1"
    assert "password" not in response.text and "internal-host" not in response.text


# Errors of the answer


def test_an_unusable_language_model_is_a_424_with_its_cause():
    response = answer(agent_client(FakeLLM(error=ScayleError("HTTP 503 from 10.0.0.1"))))

    body = assert_common_format(response, 424, "LLM_UNAVAILABLE", "system")
    assert body["causes"] == [
        {
            "source": "scayle-llm",
            "code": "UPSTREAM_ERROR",
            "visibility": "system",
            "message": "The language model could not be reached.",
        }
    ]
    assert "10.0.0.1" not in response.text


def test_a_language_model_timeout_is_a_504():
    response = answer(agent_client(FakeLLM(error=ScayleError("timeout", timed_out=True))))

    assert_common_format(response, 504, "LLM_TIMEOUT", "system")


def test_no_readable_dataset_is_a_424_with_dmms_errors_as_causes(client, fake_dmm):
    fake_dmm.errors[DATASET_A] = DmmError(
        "nope", status_code=404, causes=[{"statusCode": 404, **COMMON}]
    )

    response = answer(client)

    body = assert_common_format(response, 424, "NO_DATASET_READABLE", "user")
    assert body["causes"] == [{"statusCode": 404, **COMMON}]


# Causes built from the answers of the services called


def _response(status: int, body=None, text: str | None = None) -> httpx.Response:
    if text is not None:
        return httpx.Response(status, text=text)
    return httpx.Response(status, json=body)


def test_an_error_in_the_common_format_is_forwarded_with_its_status_and_causes():
    inner = {"source": "dg-dataset-profiler", "code": "X", "visibility": "user", "message": "m"}
    response = _response(404, {**COMMON, "causes": [inner]})

    causes = upstream_causes(response, "data-model-management", "DMM")

    assert causes == [{"statusCode": 404, **COMMON}, inner]


@pytest.mark.parametrize(
    "response",
    [
        _response(500, {"detail": "Traceback … at /srv/app.py"}),
        _response(502, text="<html>bad gateway from 10.1.2.3</html>"),
    ],
    ids=["unknown-json", "not-json"],
)
def test_an_unknown_body_is_never_copied(response):
    causes = upstream_causes(response, "data-model-management", "DMM")

    assert causes == [
        {
            "statusCode": response.status_code,
            "source": "data-model-management",
            "code": "UPSTREAM_ERROR",
            "visibility": "system",
            "message": f"DMM answered HTTP {response.status_code}.",
        }
    ]


@pytest.mark.anyio
async def test_the_dmm_client_puts_dmms_error_in_causes():
    transport = httpx.MockTransport(lambda request: _response(404, COMMON))
    dmm = DmmClient("https://dmm.test", transport=transport)

    with pytest.raises(DmmError) as raised:
        await dmm.get_dataset(DATASET_A, "token")

    assert raised.value.status_code == 404
    assert raised.value.causes == [{"statusCode": 404, **COMMON}]
    await dmm.aclose()


@pytest.mark.anyio
async def test_the_cdd_client_reports_an_unreachable_cdd_as_a_cause():
    def refuse(request):
        raise httpx.ConnectError("connection refused to 10.0.0.9")

    cdd = CddClient("https://cdd.test", transport=httpx.MockTransport(refuse))

    with pytest.raises(CddError) as raised:
        await cdd.search("q", [DATASET_A], 5, "token")

    assert raised.value.causes == [
        {
            "source": "cross-dataset-discovery",
            "code": "UPSTREAM_ERROR",
            "visibility": "system",
            "message": "Cross-dataset discovery could not be reached.",
        }
    ]
    await cdd.aclose()
