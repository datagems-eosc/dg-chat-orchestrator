"""Reads the caller's dataset context grants from the Gateway API (dg-app-api).

``GET /api/principal/me/context-grants/dataset?id=...`` answers, for the datasets asked
about, the caller's effective context roles (``dg_ds-browse``, ``dg_ds-search`` ...):
those given to the user and those given to a group the user belongs to. The call is
made with the caller's own token, as the dataset profiler and cross-dataset discovery
do.
"""

import uuid
from collections.abc import Iterable
from typing import Any

import httpx

from chat_orchestrator.clients.headers import forward_headers
from chat_orchestrator.errors import unreachable_cause, upstream_causes

GATEWAY_SOURCE = "dg-app-api"
GRANTS_PATH = "api/principal/me/context-grants/dataset"


class GatewayError(Exception):
    """The Gateway could not be reached or refused the grant query.

    ``causes`` are the entries for the common error format's ``causes``. The message
    is for the logs only.
    """

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        causes: list[dict[str, Any]] | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.causes = causes or []


class GatewayClient:
    def __init__(
        self,
        base_url: str,
        verify_ssl: bool = True,
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            verify=verify_ssl,
            timeout=httpx.Timeout(timeout, connect=min(5.0, timeout)),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def dataset_grants(
        self, dataset_ids: Iterable[uuid.UUID], token: str | None
    ) -> dict[uuid.UUID, set[str]]:
        """The caller's context roles per dataset. Datasets without any are left out."""
        ids = sorted({str(dataset_id) for dataset_id in dataset_ids})
        if not ids:
            return {}
        try:
            response = await self._client.get(
                GRANTS_PATH, params=[("id", i) for i in ids], headers=forward_headers(token)
            )
        except httpx.HTTPError as exc:
            raise GatewayError(
                f"Gateway unreachable: {exc!r}",
                causes=[unreachable_cause(GATEWAY_SOURCE, "The Gateway API could not be reached.")],
            ) from exc
        if response.status_code != 200:
            raise GatewayError(
                f"Gateway answered HTTP {response.status_code}",
                status_code=response.status_code,
                causes=upstream_causes(response, GATEWAY_SOURCE, "The Gateway API"),
            )
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise GatewayError(
                "Gateway answered an unexpected body",
                status_code=response.status_code,
                causes=[
                    unreachable_cause(
                        GATEWAY_SOURCE,
                        "The Gateway API answered the grant query with an unexpected body.",
                        status_code=response.status_code,
                    )
                ],
            )
        grants: dict[uuid.UUID, set[str]] = {}
        for key, roles in body.items():
            try:
                dataset_id = uuid.UUID(str(key))
            except ValueError:
                continue
            if isinstance(roles, list):
                grants[dataset_id] = {role for role in roles if isinstance(role, str)}
        return grants
