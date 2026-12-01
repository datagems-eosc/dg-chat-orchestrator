from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from chat_orchestrator.clients import DmmError
from chat_orchestrator.config import Settings
from chat_orchestrator.main import create_app

BASE_SETTINGS = Settings(
    base_url="",
    log_level="WARNING",
    log_json=False,
    answer_mode="mock",
    scayle_base_url="https://scayle.test/api",
    scayle_username="user",
    scayle_password="secret",
    scayle_verify_ssl=True,
    scayle_timeout=5.0,
    agent_model="test-model",
    dmm_base_url="https://dmm.test",
    dmm_verify_ssl=True,
    dmm_timeout=5.0,
    dmm_profile_format="croissant",
    enable_auth=False,
    oidc_issuer="https://idp.test/oauth/realms/dev",
    oidc_audience=None,
    oidc_verify_ssl=True,
)

DATASET_A = "9b25bc46-8bd3-4f7f-94b4-52dbc38c130f"
DATASET_B = "c893daaf-680f-4947-88e5-03fd61900795"


def make_settings(**overrides) -> Settings:
    return replace(BASE_SETTINGS, **overrides)


class FakeLLM:
    """Stands in for ScayleClient; records calls and returns a canned message."""

    def __init__(self, error: Exception | None = None):
        self.error = error
        self.models = ["test-model"]
        self.calls: list[dict] = []

    async def complete(self, model, messages, **kwargs) -> dict:
        self.calls.append({"model": model, "messages": messages, **kwargs})
        if self.error is not None:
            raise self.error
        return {"role": "assistant", "content": "ok"}

    async def list_models(self) -> list[str]:
        if self.error is not None:
            raise self.error
        return self.models


class FakeDmm:
    """Stands in for DmmClient. Datasets missing from `profiles` answer 404."""

    def __init__(self, profiles: dict[str, dict] | None = None):
        self.profiles = (
            {DATASET_A: {"name": "Athens weather"}, DATASET_B: {"name": "Zoo 2024"}}
            if profiles is None
            else profiles
        )
        self.errors: dict[str, DmmError] = {}
        self.ping_error: DmmError | None = None
        self.calls: list[dict] = []

    async def get_dataset(self, dataset_id, token, *, profile_format=None) -> dict:
        self.calls.append(
            {"dataset_id": dataset_id, "token": token, "profile_format": profile_format}
        )
        if dataset_id in self.errors:
            raise self.errors[dataset_id]
        if dataset_id not in self.profiles:
            raise DmmError("not found", status_code=404)
        return self.profiles[dataset_id]

    async def ping(self) -> str:
        if self.ping_error is not None:
            raise self.ping_error
        return "API V1 is running (version: test)"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def fake_dmm() -> FakeDmm:
    return FakeDmm()


@pytest.fixture
def client(fake_llm, fake_dmm):
    app = create_app(settings=make_settings(), llm=fake_llm, dmm=fake_dmm)
    with TestClient(app) as test_client:
        yield test_client
