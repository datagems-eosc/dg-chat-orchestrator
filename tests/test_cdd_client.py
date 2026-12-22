import json

import httpx
import pytest
import structlog

from chat_orchestrator.clients import CddClient, CddError
from chat_orchestrator.clients.headers import CORRELATION_HEADER

pytestmark = pytest.mark.anyio

DATASET = "d84d1a2e-127d-4393-91d0-afb7e4fd9c68"
RESULT = {
    "content": "LARISSA, a town of Greece, the chief place of Thessaly …",
    "dataset_id": DATASET,
    "object_id": "file-1",
    "similarity": 12.5,
}


def make_client(handler, **kwargs) -> CddClient:
    return CddClient(
        "https://cdd.test/cross-dataset-discovery", transport=httpx.MockTransport(handler), **kwargs
    )


async def test_searches_one_dataset_with_token_and_correlation_id():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"query_time": 3.1, "results": [RESULT]})

    structlog.contextvars.bind_contextvars(DGCorrelationId="corr-1")
    try:
        chunks = await make_client(handler, search_mode="hybrid").search(
            "How did the Encyclopaedia Britannica describe Larissa?", [DATASET], 10, "tok"
        )
    finally:
        structlog.contextvars.clear_contextvars()

    request = seen[0]
    assert request.method == "POST"
    assert request.url.path == "/cross-dataset-discovery/search/"
    assert request.headers["Authorization"] == "Bearer tok"
    assert request.headers[CORRELATION_HEADER] == "corr-1"
    assert json.loads(request.content) == {
        "query": "How did the Encyclopaedia Britannica describe Larissa?",
        "k": 10,
        "dataset_ids": [DATASET],
        "search_mode": "hybrid",
    }
    assert len(chunks) == 1
    assert str(chunks[0].dataset_id) == DATASET
    assert chunks[0].object_id == "file-1"
    assert chunks[0].similarity == 12.5


async def test_unusable_results_are_skipped():
    results = [
        RESULT,
        {**RESULT, "content": "  "},
        {**RESULT, "dataset_id": "not-a-uuid"},
        "not a result",
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": results})

    chunks = await make_client(handler).search("q", [DATASET], 10, None)

    assert len(chunks) == 1


@pytest.mark.parametrize("status", [401, 403, 500])
async def test_error_statuses_raise_with_the_status(status):
    client = make_client(lambda request: httpx.Response(status, json={"detail": "no"}))

    with pytest.raises(CddError) as raised:
        await client.search("q", [DATASET], 10, "tok")

    assert raised.value.status_code == status


async def test_connection_error_raises_without_status():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(CddError) as raised:
        await make_client(handler).search("q", [DATASET], 10, "tok")

    assert raised.value.status_code is None


def test_rejects_an_unknown_search_mode():
    with pytest.raises(ValueError):
        CddClient("https://cdd.test", search_mode="semantic")
