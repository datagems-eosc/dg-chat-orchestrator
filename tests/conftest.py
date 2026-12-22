import json
from dataclasses import replace
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from chat_orchestrator.clients import CddError, DmmError, GatewayError
from chat_orchestrator.config import Settings
from chat_orchestrator.main import create_app

BASE_SETTINGS = Settings(
    base_url="",
    log_level="WARNING",
    log_json=False,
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
    gateway_api_url="https://gateway.test/gw",
    cdd_base_url="https://cdd.test",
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


class FakeGateway:
    """Stands in for GatewayClient: the caller's context roles per dataset id (str)."""

    def __init__(self, grants: dict[str, list[str]] | None = None):
        self.grants = (
            {DATASET_A: ["dg_ds-browse", "dg_ds-search"], DATASET_B: ["dg_ds-power-search"]}
            if grants is None
            else grants
        )
        self.error: GatewayError | None = None
        self.calls: list[dict] = []

    async def dataset_grants(self, dataset_ids, token) -> dict:
        ids = [str(d) for d in dataset_ids]
        self.calls.append({"dataset_ids": ids, "token": token})
        if self.error is not None:
            raise self.error
        return {UUID(d): set(self.grants[d]) for d in ids if d in self.grants}

    async def aclose(self) -> None:
        pass


class FakeCdd:
    """Stands in for CddClient: records the searches and returns ``results``."""

    def __init__(self, results: list | None = None):
        self.results = results or []
        self.error: CddError | None = None
        self.ping_error: CddError | None = None
        self.searches: list[dict] = []

    async def search(self, query, dataset_ids, k, token) -> list:
        self.searches.append({"query": query, "dataset_ids": dataset_ids, "k": k, "token": token})
        if self.error is not None:
            raise self.error
        return self.results[:k]

    async def ping(self) -> str:
        if self.ping_error is not None:
            raise self.ping_error
        return "CDD is running"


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
def fake_cdd() -> FakeCdd:
    return FakeCdd()


@pytest.fixture
def client(fake_llm, fake_dmm, fake_cdd):
    app = create_app(settings=make_settings(), llm=fake_llm, dmm=fake_dmm, passage_search=fake_cdd)
    with TestClient(app) as test_client:
        yield test_client


class ScriptedLLM(FakeLLM):
    """Returns queued replies in order: a str is a text reply, a dict an assistant
    message (e.g. tool calls), an exception is raised."""

    def __init__(self, replies: list):
        super().__init__()
        self.replies = list(replies)

    async def complete(self, model, messages, **kwargs) -> dict:
        await super().complete(model, messages, **kwargs)
        if not self.replies:
            raise AssertionError("unexpected LLM call")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str):
            return {"role": "assistant", "content": reply}
        return {"role": "assistant", **reply}


def sql_reply(sql: str) -> str:
    return f"```sql\n{sql}\n```"


def tool_call(name: str, arguments: dict, call_id: str = "call_1") -> dict:
    return {
        "content": None,
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }
        ],
    }


# A small dataset of two CSV files, as a profile and files under a data root
WEATHER = "6b0a0b8e-3f6a-4c9b-9d3e-1a2b3c4d5e6f"
STATIONS_FILE = "file-stations"
DAILY_FILE = "file-daily"
STATIONS_CSV = "station_id,city\nST1,ATHENS\nST2,ATHENS\nST3,PATRAS\n"
DAILY_CSV = (
    "station_id,date,t_max\n"
    "ST1,2023-07-01,35.5\nST1,2023-07-02,31.0\n"
    "ST2,2023-07-01,29.0\nST3,2023-07-01,33.0\nST3,2023-07-02,36.5\n"
)


def file_object(file_id: str, name: str, content_url: str, encoding: str = "text/csv", **extra):
    return {
        "@type": "cr:FileObject",
        "@id": file_id,
        "name": name,
        "contentUrl": content_url,
        "encodingFormat": encoding,
        **extra,
    }


def field(name: str, file_id: str, data_type: str = "sc:Text", **statistics) -> dict:
    entry = {"name": name, "dataType": data_type, "source": {"fileObject": {"@id": file_id}}}
    if statistics:
        entry["statistics"] = statistics
    return entry


def weather_profile() -> dict:
    return {
        "name": "Weather stations",
        "description": "Daily maximum temperatures at weather stations.",
        "distribution": [
            file_object(STATIONS_FILE, "stations.csv", f"s3://dataset/{WEATHER}/stations.csv"),
            file_object(DAILY_FILE, "daily.csv", f"s3://dataset/{WEATHER}/daily.csv"),
        ],
        "recordSet": [
            {
                "name": "stations.csv",
                "field": [
                    field("station_id", STATIONS_FILE, uniqueCount=3, rowCount=3),
                    field("city", STATIONS_FILE, uniqueCount=2),
                ],
            },
            {
                "name": "daily.csv",
                "field": [
                    field("station_id", DAILY_FILE),
                    field("date", DAILY_FILE, "sc:Date"),
                    field("t_max", DAILY_FILE, "sc:Float", min=29.0, max=36.5, rowCount=5),
                ],
            },
        ],
    }


def write_weather_files(data_root: Path) -> Path:
    folder = data_root / "dataset" / WEATHER
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "stations.csv").write_text(STATIONS_CSV)
    (folder / "daily.csv").write_text(DAILY_CSV)
    return folder
