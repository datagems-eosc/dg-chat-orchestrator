from typing import Any
from urllib.parse import quote

import httpx

from chat_orchestrator.clients.headers import CORRELATION_HEADER, forward_headers
from chat_orchestrator.errors import unreachable_cause, upstream_causes

__all__ = [
    "CORRELATION_HEADER",
    "DMM_SOURCE",
    "DmmClient",
    "DmmError",
    "DmmTimeout",
    "dataset_name",
]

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

    def cause_code(self, source: str) -> str | None:
        """The code of the first cause from ``source`` (a service DMM called), if any."""
        for cause in self.causes:
            if cause.get("source") == source:
                return str(cause.get("code"))
        return None


class DmmTimeout(DmmError):
    """DMM did not answer within the timeout."""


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

    async def explore_in_dataset(
        self, ap: dict[str, Any], token: str | None, *, timeout: float
    ) -> dict[str, Any]:
        """Runs an in-dataset discovery AP: ``POST /api/v1/in-dataset-discovery/explore``.

        DMM sends the AP to in-dataset discovery's ``explore4ap``, which writes SQL for
        the dataset's database. DMM then runs the SQL, stores the result and the
        executed AP (the AP log), and returns ``{"ap": ..., "metadata": ...}``: the
        ``metadata`` are in-dataset discovery's answer, with the fields of its
        ``GET /explore``. HTTP 207 means DMM could not run the query itself
        (``query_error``); the metadata still hold in-dataset discovery's own run.
        """
        try:
            response = await self._client.post(
                "api/v1/in-dataset-discovery/explore",
                json={"ap": ap},
                headers=forward_headers(token),
                timeout=httpx.Timeout(timeout, connect=min(5.0, timeout)),
            )
        except httpx.TimeoutException as exc:
            raise DmmTimeout(
                f"DMM timed out: {exc!r}",
                causes=[unreachable_cause(DMM_SOURCE, "DMM did not answer in time.")],
            ) from exc
        except httpx.HTTPError as exc:
            raise DmmError(
                f"DMM unreachable: {exc!r}",
                causes=[unreachable_cause(DMM_SOURCE, "DMM could not be reached.")],
            ) from exc

        if response.status_code not in (200, 207):
            raise DmmError(
                f"DMM answered HTTP {response.status_code} for in-dataset discovery",
                status_code=response.status_code,
                causes=upstream_causes(response, DMM_SOURCE, "DMM"),
            )
        try:
            content = response.json()["content"]
        except (ValueError, KeyError, TypeError):
            content = None
        if not isinstance(content, dict) or not isinstance(content.get("metadata"), dict):
            raise DmmError(
                f"unexpected DMM payload: {response.text[:300]}",
                status_code=response.status_code,
                causes=[
                    unreachable_cause(
                        DMM_SOURCE,
                        "DMM returned an unexpected answer.",
                        status_code=response.status_code,
                    )
                ],
            )
        return content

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
