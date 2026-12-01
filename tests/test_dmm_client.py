import httpx
import pytest
import structlog

from chat_orchestrator.clients import DmmClient, DmmError
from chat_orchestrator.clients.dmm import CORRELATION_HEADER, dataset_name

pytestmark = pytest.mark.anyio

DATASET = "c893daaf-680f-4947-88e5-03fd61900795"
PROFILE = {"@type": "sc:Dataset", "name": "Zoo 2024"}


def make_client(handler) -> DmmClient:
    return DmmClient("https://dmm.test/dmm", transport=httpx.MockTransport(handler))


async def test_reads_the_profile_with_token_format_and_correlation_id():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"code": 200, "message": "ok", "dataset": PROFILE})

    structlog.contextvars.bind_contextvars(DGCorrelationId="corr-1")
    try:
        profile = await make_client(handler).get_dataset(DATASET, "tok", profile_format="croissant")
    finally:
        structlog.contextvars.clear_contextvars()

    assert profile == PROFILE
    request = seen[0]
    assert request.url.path == f"/dmm/api/v1/dataset/get/{DATASET}"
    assert request.url.params["format"] == "croissant"
    assert request.headers["Authorization"] == "Bearer tok"
    assert request.headers[CORRELATION_HEADER] == "corr-1"


async def test_raw_graph_format_sends_no_format_and_no_token_when_absent():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"dataset": {"nodes": [], "edges": []}})

    await make_client(handler).get_dataset(DATASET, None, profile_format=None)

    assert "format" not in seen[0].url.params
    assert "Authorization" not in seen[0].headers


@pytest.mark.parametrize("status", [401, 403, 404, 500, 502])
async def test_error_statuses_raise_with_the_status(status):
    client = make_client(lambda request: httpx.Response(status, json={"detail": "x"}))

    with pytest.raises(DmmError) as excinfo:
        await client.get_dataset(DATASET, "tok")
    assert excinfo.value.status_code == status


async def test_unexpected_payload_raises():
    client = make_client(lambda request: httpx.Response(200, json={"datasets": []}))

    with pytest.raises(DmmError, match="unexpected DMM payload"):
        await client.get_dataset(DATASET, "tok")


async def test_connection_error_raises_without_status():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(DmmError) as excinfo:
        await make_client(handler).get_dataset(DATASET, "tok")
    assert excinfo.value.status_code is None


async def test_ping_returns_the_status_message():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/dmm/api/v1"
        assert "Authorization" not in request.headers
        return httpx.Response(200, json={"message": "API V1 is running (version: 0.4.7)"})

    assert await make_client(handler).ping() == "API V1 is running (version: 0.4.7)"


@pytest.mark.parametrize(
    "profile, expected",
    [
        ({"name": " Zoo 2024 "}, "Zoo 2024"),
        (
            {
                "nodes": [
                    {"labels": ["cr:FileObject"], "properties": {"name": "data.csv"}},
                    {"labels": ["sc:Dataset"], "properties": {"name": "Athens weather"}},
                ]
            },
            "Athens weather",
        ),
        ({"nodes": [{"labels": ["sc:Dataset"], "properties": {}}]}, None),
        ({}, None),
    ],
    ids=["croissant", "moma-graph", "graph-without-name", "empty"],
)
def test_dataset_name(profile, expected):
    assert dataset_name(profile) == expected
