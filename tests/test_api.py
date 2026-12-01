import uuid

import pytest

from chat_orchestrator.clients import DmmError
from chat_orchestrator.config import Settings
from chat_orchestrator.llm import ScayleError
from chat_orchestrator.main import CORRELATION_HEADER
from chat_orchestrator.schemas import MAX_DATASETS, MAX_QUESTION_LENGTH

from .conftest import DATASET_A, DATASET_B, make_settings


def ask(client, **body):
    payload = {"question": "Mean temperature in Athens in 2020?", "dataset_ids": [DATASET_A]}
    payload.update(body)
    return client.post("/api/v1/answer", json=payload)


def test_returns_a_mock_markdown_answer(client):
    response = ask(client)

    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "mock"
    assert body["model"] is None
    assert body["answer"].startswith("**Mock answer.**")
    assert "> Mean temperature in Athens in 2020?" in body["answer"]
    assert f"- Athens weather (`{DATASET_A}`)" in body["answer"]
    assert body["sources"] == [
        {"dataset_id": DATASET_A, "name": "Athens weather", "object_id": None}
    ]
    assert [step["action"] for step in body["steps"]] == ["load_profile", "final_answer"]


def test_profiles_are_read_with_the_callers_token(client, fake_dmm):
    ask(client, dataset_ids=[DATASET_A, DATASET_B])
    client.post(
        "/api/v1/answer",
        json={"question": "q", "dataset_ids": [DATASET_A]},
        headers={"Authorization": "Bearer user-token"},
    )

    assert {call["dataset_id"] for call in fake_dmm.calls[:2]} == {DATASET_A, DATASET_B}
    assert fake_dmm.calls[0]["profile_format"] == "croissant"
    assert fake_dmm.calls[-1]["token"] == "user-token"


def test_duplicate_dataset_ids_are_loaded_once(client, fake_dmm):
    ask(client, dataset_ids=[DATASET_A, DATASET_A])

    assert len(fake_dmm.calls) == 1


@pytest.mark.parametrize(
    "status, detail",
    [
        (403, "Not allowed to read this dataset."),
        (404, "Dataset not found."),
        (None, "The dataset's profile could not be loaded."),
    ],
)
def test_unreadable_dataset_is_reported_and_skipped(client, fake_dmm, status, detail):
    fake_dmm.errors[DATASET_B] = DmmError("nope", status_code=status)

    body = ask(client, dataset_ids=[DATASET_A, DATASET_B]).json()

    failed = [step for step in body["steps"] if step["status"] == "failed"]
    assert failed == [
        {
            "action": "load_profile",
            "status": "failed",
            "dataset_id": DATASET_B,
            "detail": detail,
            "latency_ms": failed[0]["latency_ms"],
        }
    ]
    assert [source["dataset_id"] for source in body["sources"]] == [DATASET_A]
    assert DATASET_B not in body["answer"]


def test_answer_says_so_when_no_profile_loads(client, fake_dmm):
    fake_dmm.profiles = {}

    body = ask(client).json()

    assert "None of the datasets' profiles could be loaded." in body["answer"]
    assert body["sources"] == []


def test_chunks_are_accepted(client):
    chunk = {
        "content": "Students work in pairs on worked examples.",
        "dataset_id": DATASET_A,
        "object_id": "38d53b0e",
        "similarity": 0.82,
        "metadata": {"page": 3},
        "unknown_field": "ignored",
    }

    body = ask(client, chunks=[chunk]).json()

    assert "It received 1 passage(s) from dataset discovery." in body["answer"]


@pytest.mark.parametrize(
    "body",
    [
        {"question": "   ", "dataset_ids": [DATASET_A]},
        {"question": "a" * (MAX_QUESTION_LENGTH + 1), "dataset_ids": [DATASET_A]},
        {"question": "q", "dataset_ids": []},
        {"question": "q"},
        {"question": "q", "dataset_ids": ["not-a-uuid"]},
        {"question": "q", "dataset_ids": [str(uuid.uuid4()) for _ in range(MAX_DATASETS + 1)]},
        {"question": "q", "dataset_ids": [DATASET_A], "chunks": [{"content": "x"}]},
        {
            "question": "q",
            "dataset_ids": [DATASET_A],
            "chunks": [{"content": "", "dataset_id": DATASET_A}],
        },
    ],
    ids=[
        "blank-question",
        "overlong-question",
        "no-datasets",
        "missing-datasets",
        "bad-uuid",
        "too-many-datasets",
        "chunk-without-dataset",
        "empty-chunk",
    ],
)
def test_invalid_requests_are_rejected(client, fake_dmm, body):
    assert client.post("/api/v1/answer", json=body).status_code == 422
    assert fake_dmm.calls == []


def test_unknown_answer_mode_is_refused():
    with pytest.raises(ValueError, match="ANSWER_MODE"):
        make_settings(answer_mode="agent")


def test_settings_default_to_mock_mode(monkeypatch):
    monkeypatch.delenv("ANSWER_MODE", raising=False)
    monkeypatch.setenv("DMM_PROFILE_FORMAT", "")

    settings = Settings.from_env()

    assert settings.answer_mode == "mock"
    assert settings.dmm_profile_format is None


def test_correlation_id_is_echoed(client):
    response = client.post(
        "/api/v1/answer",
        json={"question": "q", "dataset_ids": [DATASET_A]},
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


def test_health_check_reports_healthy(client):
    body = client.get("/monitoring/health-check").json()

    assert body["status"] == "healthy"
    assert body["scayle"]["model_available"] is True
    assert body["dmm"]["status"] == "healthy"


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
    assert "cannot connect" in response.json()["scayle"]["message"]


def test_health_check_reports_unreachable_dmm(client, fake_dmm):
    fake_dmm.ping_error = DmmError("connection refused")

    response = client.get("/monitoring/health-check")

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["scayle"]["status"] == "healthy"
    assert "connection refused" in response.json()["dmm"]["message"]


def test_openapi_and_swagger_are_served(client):
    spec = client.get("/openapi.json").json()

    assert "/api/v1/answer" in spec["paths"]
    assert client.get("/swagger").status_code == 200
