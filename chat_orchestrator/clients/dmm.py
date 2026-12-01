from typing import Any
from urllib.parse import quote

import httpx
import structlog

# Header the Gateway API uses to correlate a request across DataGEMS services
CORRELATION_HEADER = "x-tracking-correlation"


class DmmError(Exception):
    """DMM could not be reached or refused the request.

    ``status_code`` is DMM's HTTP status, or None when it could not be reached.
    """

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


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

    @staticmethod
    def _headers(token: str | None) -> dict[str, str]:
        headers = {"accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        correlation_id = structlog.contextvars.get_contextvars().get("DGCorrelationId")
        if correlation_id:
            headers[CORRELATION_HEADER] = correlation_id
        return headers

    async def get_dataset(
        self, dataset_id: str, token: str | None, *, profile_format: str | None = "croissant"
    ) -> dict[str, Any]:
        """The dataset's profile, as the caller may see it."""
        params = {"format": profile_format} if profile_format else None
        path = f"api/v1/dataset/get/{quote(dataset_id, safe='')}"
        try:
            response = await self._client.get(path, params=params, headers=self._headers(token))
        except httpx.HTTPError as exc:
            raise DmmError(f"DMM unreachable: {exc!r}") from exc

        if response.status_code != 200:
            raise DmmError(
                f"DMM answered HTTP {response.status_code} for dataset {dataset_id}",
                status_code=response.status_code,
            )
        try:
            dataset = response.json()["dataset"]
        except (ValueError, KeyError, TypeError) as exc:
            raise DmmError(f"unexpected DMM payload: {response.text[:300]}") from exc
        if not isinstance(dataset, dict):
            raise DmmError(f"unexpected DMM payload: {response.text[:300]}")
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
