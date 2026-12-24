import uuid

import pytest

from chat_orchestrator.clients import CddError, DmmError
from chat_orchestrator.config import Settings
from chat_orchestrator.llm import ScayleError
from chat_orchestrator.main import CORRELATION_HEADER
from chat_orchestrator.schemas import MAX_DATASETS, MAX_QUESTION_LENGTH

from .conftest import DATASET_A, DATASET_B

CONVERSATION = "7d0c4f6e-2b1a-4c9e-9f3d-5a8e1c2b7d40"


def ask(client, **body):
    payload = {"question": "Mean temperature in Athens in 2020?", "datasetIds": [DATASET_A]}
    payload.update(body)
    return client.post("/api/v1/answer", json=payload)


def answer_markdown(body) -> str:
    [entry] = [e for e in body["entries"] if e["status"] == 0]
    assert (entry["result"]["kind"], entry["result"]["kindName"]) == (2, "Markdown")
    return entry["result"]["markdown"]


def failed_entries(body) -> list[dict]:
    return [e for e in body["entries"] if e["status"] == 1]


def test_returns_the_agents_markdown_answer(client, fake_llm):
    response = ask(client, conversationId=CONVERSATION)

    assert response.status_code == 200
    body = response.json()
    assert (body["question"], body["status"], body["statusName"]) == (
        "Mean temperature in Athens in 2020?",
        0,
        "Success",
    )
    assert failed_entries(body) == []
    # The fake model plans "ok", then answers "ok" without calling a tool
    assert answer_markdown(body) == "ok"
    assert "Athens weather" in fake_llm.calls[0]["messages"][0]["content"]  # profile summary


def test_the_conversation_id_is_optional_and_steps_are_returned(client):
    body = ask(client).json()

    # The Gateway's InDataExplore: the Gateway keeps the conversation
    assert set(body) == {"question", "status", "statusName", "entries", "steps"}
    assert [(s["step"], s["type"], s["status"]) for s in body["steps"]] == [
        (1, "plan", "ok"),
        (2, "answer", "ok"),
    ]
    [entry] = body["entries"]
    assert set(entry) == {"process", "result", "status", "statusName"}


def test_snake_case_names_are_not_accepted(client, fake_dmm):
    response = client.post("/api/v1/answer", json={"question": "q", "dataset_ids": [DATASET_A]})

    assert response.status_code == 422
    assert fake_dmm.calls == []


def test_passages_in_the_request_are_ignored(client):
    chunk = {"content": "Students work in pairs.", "dataset_id": DATASET_A}

    response = ask(client, chunks=[chunk])

    assert response.status_code == 200
    assert "passage" not in answer_markdown(response.json())


def test_profiles_are_read_with_the_callers_token(client, fake_dmm):
    ask(client, datasetIds=[DATASET_A, DATASET_B])
    client.post(
        "/api/v1/answer",
        json={"question": "q", "datasetIds": [DATASET_A]},
        headers={"Authorization": "Bearer user-token"},
    )

    assert {call["dataset_id"] for call in fake_dmm.calls[:2]} == {DATASET_A, DATASET_B}
    assert fake_dmm.calls[0]["profile_format"] == "croissant"
    assert fake_dmm.calls[-1]["token"] == "user-token"


def test_duplicate_dataset_ids_are_loaded_once(client, fake_dmm):
    ask(client, datasetIds=[DATASET_A, DATASET_A])

    assert len(fake_dmm.calls) == 1


@pytest.mark.parametrize(
    "status, code",
    [
        (403, "DATASET_NOT_ALLOWED"),
        (404, "DATASET_NOT_FOUND"),
        (None, "DATASET_NOT_READABLE"),
    ],
)
def test_an_unreadable_dataset_is_a_partial_answer_not_a_failure(client, fake_dmm, status, code):
    cause = {
        "statusCode": status,
        "source": "data-model-management",
        "code": "X",
        "visibility": "system",
        "message": "m",
    }
    fake_dmm.errors[DATASET_B] = DmmError("nope", status_code=status, causes=[cause])

    response = ask(client, datasetIds=[DATASET_A, DATASET_B], conversationId=CONVERSATION)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == 0  # the other dataset answered
    [failed] = failed_entries(body)
    assert failed["result"]["kind"] == 0 and failed["result"]["message"]
    error = failed["error"]
    assert error["source"] == "dg-chat-orchestrator"
    assert error["code"] == code
    assert error["visibility"] == "user"
    assert error["context"] == {"datasetId": DATASET_B}
    assert error["causes"] == [cause]
    assert error["correlationId"] == response.headers[CORRELATION_HEADER]
    assert DATASET_B not in answer_markdown(body)


@pytest.mark.parametrize(
    "body",
    [
        {"question": "   ", "datasetIds": [DATASET_A]},
        {"question": "a" * (MAX_QUESTION_LENGTH + 1), "datasetIds": [DATASET_A]},
        {"question": "q", "datasetIds": []},
        {"question": "q"},
        {"question": "q", "datasetIds": ["not-a-uuid"]},
        {"question": "q", "datasetIds": [str(uuid.uuid4()) for _ in range(MAX_DATASETS + 1)]},
        {"question": "q", "datasetIds": [DATASET_A], "conversationId": "not-a-uuid"},
    ],
    ids=[
        "blank-question",
        "overlong-question",
        "no-datasets",
        "missing-datasets",
        "bad-uuid",
        "too-many-datasets",
        "bad-conversation-id",
    ],
)
def test_invalid_requests_are_rejected(client, fake_dmm, body):
    response = client.post("/api/v1/answer", json=body)

    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert fake_dmm.calls == []


def test_an_empty_profile_format_means_dmm_default(monkeypatch):
    monkeypatch.setenv("DMM_PROFILE_FORMAT", "")

    assert Settings.from_env().dmm_profile_format is None


def test_correlation_id_is_echoed(client):
    response = client.post(
        "/api/v1/answer",
        json={"question": "q", "datasetIds": [DATASET_A]},
        headers={CORRELATION_HEADER: "abc-123"},
    )

    assert response.headers[CORRELATION_HEADER] == "abc-123"


def test_correlation_id_is_generated_when_missing_or_invalid(client):
    missing = client.get("/monitoring/ready").headers[CORRELATION_HEADER]
    invalid = client.get("/monitoring/ready", headers={CORRELATION_HEADER: "bad\nvalue"}).headers[
        CORRELATION_HEADER
    ]

    assert uuid.UUID(missing)
    assert uuid.UUID(invalid)


def test_liveness_and_readiness(client):
    assert client.get("/").json()["service"] == "dg-chat-orchestrator"
    assert client.get("/monitoring/ready").json() == {"status": "ready"}


def test_root_and_health_check_report_the_release(client):
    assert client.get("/").json()["version"] == "v1.1.0"
    assert client.get("/monitoring/health-check").json()["version"] == "v1.1.0"


def test_health_check_reports_healthy(client):
    body = client.get("/monitoring/health-check").json()

    assert body["status"] == "healthy"
    assert body["scayle"]["model_available"] is True
    assert body["dmm"]["status"] == "healthy"
    assert body["cdd"]["status"] == "healthy"


def test_health_check_reports_missing_model(client, fake_llm):
    fake_llm.models = ["other-model"]

    body = client.get("/monitoring/health-check").json()

    assert body["status"] == "degraded"
    assert body["scayle"]["model_available"] is False


def test_health_check_reports_unreachable_scayle(client, fake_llm):
    fake_llm.error = ScayleError("cannot connect")

    response = client.get("/monitoring/health-check")

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    # The public endpoint does not echo the cause (it may name hosts); the log has it
    assert "cannot connect" not in response.json()["scayle"]["message"]
    assert "unreachable" in response.json()["scayle"]["message"]


def test_health_check_reports_unreachable_dmm(client, fake_dmm):
    fake_dmm.ping_error = DmmError("connection refused")

    response = client.get("/monitoring/health-check")

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["scayle"]["status"] == "healthy"
    assert "connection refused" not in response.json()["dmm"]["message"]
    assert "unreachable" in response.json()["dmm"]["message"]


def test_openapi_and_swagger_are_served(client):
    spec = client.get("/openapi.json").json()

    assert "/api/v1/answer" in spec["paths"]
    assert client.get("/swagger").status_code == 200


def test_health_check_reports_unreachable_cdd(client, fake_cdd):
    fake_cdd.ping_error = CddError("connection refused")

    response = client.get("/monitoring/health-check")

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["dmm"]["status"] == "healthy"
    assert "connection refused" not in response.json()["cdd"]["message"]
    assert "unreachable" in response.json()["cdd"]["message"]


@pytest.mark.parametrize(
    ("overrides", "missing"),
    [
        ({"dmm_base_url": ""}, "DMM_BASE_URL"),
        ({"cdd_base_url": ""}, "CDD_BASE_URL"),
        ({"enable_auth": True, "oidc_issuer": ""}, "OIDC_ISSUER"),
        ({"enable_auth": True, "gateway_api_url": ""}, "GATEWAY_API_URL"),
    ],
)
def test_the_service_does_not_start_without_a_required_setting(overrides, missing):
    from fastapi.testclient import TestClient

    from chat_orchestrator.main import create_app

    from .conftest import FakeCdd, FakeDmm, FakeLLM, make_settings

    app = create_app(
        settings=make_settings(**overrides), llm=FakeLLM(), dmm=FakeDmm(), passage_search=FakeCdd()
    )
    with pytest.raises(RuntimeError, match=missing), TestClient(app):
        pass
