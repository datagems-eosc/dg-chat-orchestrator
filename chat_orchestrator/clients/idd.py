from typing import Any

import httpx

from chat_orchestrator.clients.headers import forward_headers
from chat_orchestrator.errors import unreachable_cause, upstream_causes

__all__ = ["IDD_SOURCE", "IddClient", "IddError", "IddTimeout"]

IDD_SOURCE = "in-dataset-discovery"
_TIMED_OUT = "In-dataset discovery did not answer in time."
_UNREACHABLE = "In-dataset discovery could not be reached."


class IddError(Exception):
    """In-dataset discovery (IDD) could not be reached or refused the request.

    ``status_code`` is IDD's HTTP status, or None when it could not be reached.
    ``causes`` are the entries for the common error format's ``causes``: IDD's own
    error object when it sent one, otherwise a generic entry. ``code`` is the code of
    IDD's error object, when it sent one. The message is for the logs only.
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

    @property
    def code(self) -> str | None:
        if self.causes and self.causes[0].get("source") == IDD_SOURCE:
            return str(self.causes[0].get("code"))
        return None


class IddTimeout(IddError):
    """IDD did not answer within the timeout."""


class IddClient:
    """Calls in-dataset discovery's weather agent (ZHAW).

    ``GET /explore?question=`` runs IDD's ERA5-Land pipeline: it finds the places named
    in the question (Wikidata and OpenStreetMap), writes SQL for the ERA5-Land database
    and runs it. IDD reads the database configured in its own deployment, so the
    request carries only the question. IDD requires a token with its audience
    (``in-dataset-discovery``) and does not check dataset grants on this endpoint:
    the caller's grant is checked before this client is used. This client forwards the
    caller's token and the request's correlation id.
    """

    def __init__(
        self,
        base_url: str,
        verify_ssl: bool = True,
        timeout: float = 180.0,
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

    async def explore(self, question: str, token: str | None) -> dict[str, Any]:
        """IDD's answer to a weather question: the SQL it ran and the rows it found."""
        try:
            response = await self._client.get(
                "explore", params={"question": question}, headers=forward_headers(token)
            )
        except httpx.TimeoutException as exc:
            raise IddTimeout(
                f"IDD timed out: {exc!r}",
                causes=[unreachable_cause(IDD_SOURCE, _TIMED_OUT)],
            ) from exc
        except httpx.HTTPError as exc:
            raise IddError(
                f"IDD unreachable: {exc!r}",
                causes=[unreachable_cause(IDD_SOURCE, _UNREACHABLE)],
            ) from exc

        if response.status_code != 200:
            raise IddError(
                f"IDD answered HTTP {response.status_code}",
                status_code=response.status_code,
                causes=upstream_causes(response, IDD_SOURCE, "In-dataset discovery"),
            )
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise IddError(
                f"unexpected IDD payload: {response.text[:300]}",
                status_code=200,
                causes=[
                    unreachable_cause(
                        IDD_SOURCE,
                        "In-dataset discovery returned an unexpected answer.",
                        status_code=200,
                    )
                ],
            )
        return body

    async def ping(self) -> str:
        """IDD's health endpoint, which needs no token. Returns its status."""
        try:
            response = await self._client.get("health")
        except httpx.HTTPError as exc:
            raise IddError(f"IDD unreachable: {exc!r}") from exc
        if response.status_code != 200:
            raise IddError(f"IDD answered HTTP {response.status_code}", response.status_code)
        try:
            body = response.json()
        except ValueError as exc:
            raise IddError(f"unexpected IDD payload: {response.text[:300]}") from exc
        status = body.get("status") if isinstance(body, dict) else None
        version = body.get("version") if isinstance(body, dict) else None
        if status != "ok":
            raise IddError(f"IDD status is {status!r}")
        return f"IDD is running (version: {version})" if version else "IDD is running"
