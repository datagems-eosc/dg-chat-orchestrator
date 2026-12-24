"""Dataset context grants (dg-feature-tracking#8, A4): a dataset is used only when the
caller holds dg_ds-search or dg_ds-power-search on it."""

import uuid

import httpx
import pytest

from chat_orchestrator.clients import GatewayClient, GatewayError

from .conftest import DATASET_A, DATASET_B, FakeDmm, FakeGateway
from .test_auth import make_client, make_token


def ask(client, token, dataset_ids):
    return client.post(
        "/api/v1/answer",
        json={"question": "q", "datasetIds": dataset_ids},
        headers={"Authorization": f"Bearer {token}"},
    )


def loaded(dmm: FakeDmm) -> list[str]:
    return [call["dataset_id"] for call in dmm.calls]


def test_a_dataset_with_a_search_grant_is_used():
    dmm, gateway = FakeDmm(), FakeGateway()
    token = make_token()

    response = ask(make_client(dmm=dmm, gateway=gateway), token, [DATASET_A, DATASET_B])

    assert response.status_code == 200
    assert response.json()["status"] == 0
    assert [e["status"] for e in response.json()["entries"]] == [0]
    assert loaded(dmm) == [DATASET_A, DATASET_B]  # dg_ds-search and dg_ds-power-search
    assert gateway.calls == [{"dataset_ids": [DATASET_A, DATASET_B], "token": token}]


def test_a_dataset_without_a_search_grant_is_left_out_and_reported():
    dmm = FakeDmm()
    gateway = FakeGateway({DATASET_A: ["dg_ds-search"], DATASET_B: ["dg_ds-browse"]})

    response = ask(make_client(dmm=dmm, gateway=gateway), make_token(), [DATASET_A, DATASET_B])

    assert response.status_code == 200
    denied, answered = response.json()["entries"]
    assert (denied["status"], answered["status"]) == (1, 0)
    error = denied["error"]
    assert (error["code"], error["visibility"]) == ("DATASET_NOT_ALLOWED", "user")
    assert error["context"]["datasetId"] == DATASET_B
    assert loaded(dmm) == [DATASET_A]  # the profile of B is never read


def test_no_dataset_with_a_search_grant_is_forbidden():
    dmm = FakeDmm()
    gateway = FakeGateway({DATASET_B: ["dg_ds-browse", "dg_ds-download"]})

    response = ask(make_client(dmm=dmm, gateway=gateway), make_token(), [DATASET_A, DATASET_B])

    assert response.status_code == 403
    body = response.json()
    assert (body["code"], body["visibility"]) == ("NO_DATASET_ALLOWED", "user")
    assert body["context"]["datasetIds"] == [DATASET_A, DATASET_B]
    assert dmm.calls == []


@pytest.mark.parametrize("role", ["dg_admin", "dg_system"])
def test_admins_and_system_clients_are_not_checked(role):
    gateway = FakeGateway({})

    response = ask(
        make_client(gateway=gateway), make_token(realm_access={"roles": [role]}), [DATASET_A]
    )

    assert response.status_code == 200
    assert gateway.calls == []


def test_curators_need_a_grant_like_any_user():
    token = make_token(realm_access={"roles": ["dg_dataset-curator"]})

    assert ask(make_client(gateway=FakeGateway({})), token, [DATASET_A]).status_code == 403


def test_a_gateway_failure_is_not_reported_as_missing_permissions():
    gateway = FakeGateway()
    gateway.error = GatewayError(
        "down",
        status_code=503,
        causes=[
            {
                "statusCode": 503,
                "source": "dg-app-api",
                "code": "X",
                "visibility": "system",
                "message": "down",
            }
        ],
    )

    response = ask(make_client(gateway=gateway), make_token(), [DATASET_A])

    assert response.status_code == 424
    body = response.json()
    assert body["code"] == "GATEWAY_ERROR"
    assert body["causes"][0]["source"] == "dg-app-api"


def test_grants_are_not_checked_with_authentication_off(client, fake_dmm):
    # The conftest client has ENABLE_AUTH=false and no Gateway stand-in: no call is made
    response = client.post("/api/v1/answer", json={"question": "q", "datasetIds": [DATASET_A]})

    assert response.status_code == 200


# GatewayClient


def gateway_client(handler) -> GatewayClient:
    return GatewayClient("https://gw.test/gw", transport=httpx.MockTransport(handler))


@pytest.mark.anyio
async def test_gateway_client_reads_the_grants_with_the_callers_token():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(
            200, json={DATASET_A: ["dg_ds-browse", "dg_ds-search"], "not-a-uuid": ["x"]}
        )

    grants = await gateway_client(handler).dataset_grants(
        [uuid.UUID(DATASET_B), uuid.UUID(DATASET_A)], "tok"
    )

    assert grants == {uuid.UUID(DATASET_A): {"dg_ds-browse", "dg_ds-search"}}
    assert seen["url"].startswith("https://gw.test/gw/api/principal/me/context-grants/dataset?")
    assert f"id={DATASET_A}" in seen["url"] and f"id={DATASET_B}" in seen["url"]
    assert seen["auth"] == "Bearer tok"


@pytest.mark.anyio
async def test_gateway_client_forwards_the_gateways_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={
                "source": "dg-app-api",
                "code": "UNAUTHORIZED",
                "visibility": "system",
                "message": "no",
            },
        )

    with pytest.raises(GatewayError) as caught:
        await gateway_client(handler).dataset_grants([uuid.UUID(DATASET_A)], "tok")

    assert caught.value.status_code == 401
    assert caught.value.causes[0] == {
        "statusCode": 401,
        "source": "dg-app-api",
        "code": "UNAUTHORIZED",
        "visibility": "system",
        "message": "no",
    }


@pytest.mark.anyio
async def test_gateway_client_reports_an_unreachable_gateway():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(GatewayError) as caught:
        await gateway_client(handler).dataset_grants([uuid.UUID(DATASET_A)], "tok")

    assert caught.value.causes[0]["source"] == "dg-app-api"
    assert "refused" not in caught.value.causes[0]["message"]
