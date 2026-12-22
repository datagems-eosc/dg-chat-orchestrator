from typing import Any
from urllib.parse import quote

import httpx

from chat_orchestrator.clients.headers import CORRELATION_HEADER, forward_headers
from chat_orchestrator.errors import unreachable_cause, upstream_causes

__all__ = ["CORRELATION_HEADER", "DMM_SOURCE", "DmmClient", "DmmError", "dataset_name"]

DMM_SOURCE = "data-model-management"


class DmmError(Exception):
    """DMM could not be reached or refused the request.

    ``status_code`` is DMM's HTTP status, or None when it could not be reached.
    ``causes`` are the entries for the common error format's ``causes``: DMM's own
    error object when it sent one, otherwise a generic entry. The message is for the
    logs only.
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


class DmmClient:
    """Reads dataset profiles from Data Model Management (DMM).

    ``GET /api/v1/dataset/get/{id}`` returns the dataset as MoMa holds it: the
    profile the dataset profiler wrote, as a graph of nodes and edges, or as
    Croissant JSON-LD with ``format=croissant``. DMM requires a token with its
    audience (``data-model-management-api``) and forwards it to MoMa, which only
    returns datasets the caller may see. This client forwards the caller's token
    and the request's correlation id.
    """

    def __init__(
        self,
        base_url: str,
        verify_ssl: bool = True,
        timeout: float = 30.0,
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

    async def get_dataset(
        self, dataset_id: str, token: str | None, *, profile_format: str | None = "croissant"
    ) -> dict[str, Any]:
        """The dataset's profile, as the caller may see it."""
        params = {"format": profile_format} if profile_format else None
        path = f"api/v1/dataset/get/{quote(dataset_id, safe='')}"
        try:
            response = await self._client.get(path, params=params, headers=forward_headers(token))
        except httpx.HTTPError as exc:
            raise DmmError(
                f"DMM unreachable: {exc!r}",
                causes=[unreachable_cause(DMM_SOURCE, "DMM could not be reached.")],
            ) from exc

        if response.status_code != 200:
            raise DmmError(
                f"DMM answered HTTP {response.status_code} for dataset {dataset_id}",
                status_code=response.status_code,
                causes=upstream_causes(response, DMM_SOURCE, "DMM"),
            )
        unexpected = [
            unreachable_cause(DMM_SOURCE, "DMM returned an unexpected answer.", status_code=200)
        ]
        try:
            dataset = response.json()["dataset"]
        except (ValueError, KeyError, TypeError) as exc:
            raise DmmError(
                f"unexpected DMM payload: {response.text[:300]}", causes=unexpected
            ) from exc
        if not isinstance(dataset, dict):
            raise DmmError(f"unexpected DMM payload: {response.text[:300]}", causes=unexpected)
        return dataset

    async def ping(self) -> str:
        """DMM's API root, which needs no token. Returns its status message."""
        try:
            response = await self._client.get("api/v1")
        except httpx.HTTPError as exc:
            raise DmmError(f"DMM unreachable: {exc!r}") from exc
        if response.status_code != 200:
            raise DmmError(f"DMM answered HTTP {response.status_code}", response.status_code)
        try:
            return str(response.json().get("message", ""))
        except ValueError as exc:
            raise DmmError(f"unexpected DMM payload: {response.text[:300]}") from exc


def dataset_name(profile: dict[str, Any]) -> str | None:
    """The dataset's name in a Croissant document or a MoMa graph, if it has one."""
    name = profile.get("name")
    if isinstance(name, str) and name.strip():
        return name.strip()
    for node in profile.get("nodes", []) or []:
        if isinstance(node, dict) and "sc:Dataset" in (node.get("labels") or []):
            name = (node.get("properties") or {}).get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()
    return None
