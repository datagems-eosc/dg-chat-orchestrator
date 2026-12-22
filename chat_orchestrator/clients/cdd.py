"""Searches datasets for passages with cross-dataset discovery (CDD).

text_qa searches CDD for its own question, in one dataset, and answers from what that
search returns. The question is the one the step must answer, with earlier results
written in (the city found in a table, then what an encyclopaedia says about that
city), so the passages fit that step rather than the user's whole question.
"""

from typing import Any
from uuid import UUID

import httpx

from chat_orchestrator.clients.headers import forward_headers
from chat_orchestrator.errors import unreachable_cause, upstream_causes
from chat_orchestrator.schemas import MAX_CHUNK_LENGTH, Chunk

SEARCH_MODES = ("sparse", "dense", "hybrid")
MAX_TOP_K = 100
CDD_SOURCE = "cross-dataset-discovery"


class CddError(Exception):
    """CDD could not be reached or refused the search.

    ``status_code`` is CDD's HTTP status, or None when it could not be reached.
    ``causes`` are the entries for the common error format's ``causes``: CDD's own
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


def to_chunks(results: Any) -> list[Chunk]:
    """CDD's search results as passages; results that are not usable are skipped."""
    chunks: list[Chunk] = []
    for result in results if isinstance(results, list) else []:
        if not isinstance(result, dict):
            continue
        content = result.get("content")
        if not isinstance(content, str) or not content.strip():
            continue
        try:
            dataset_id = UUID(str(result.get("dataset_id")))
        except ValueError:
            continue
        object_id = result.get("object_id")
        similarity = result.get("similarity")
        metadata = result.get("metadata")
        chunks.append(
            Chunk(
                content=content[:MAX_CHUNK_LENGTH],
                dataset_id=dataset_id,
                object_id=str(object_id)[:256] if object_id is not None else None,
                similarity=float(similarity) if isinstance(similarity, int | float) else None,
                metadata=metadata if isinstance(metadata, dict) else {},
            )
        )
    return chunks


class CddClient:
    """Calls CDD's ``POST /search/``.

    The request is ``{query, k, dataset_ids, search_mode}``; the answer is ``{query_time,
    results: [{content, dataset_id, object_id, similarity}]}``, the fields of
    ``Chunk``. CDD requires a token with its audience
    (``cross-dataset-discovery-api``) and the role ``dg_user``, and returns only passages
    of datasets the caller may search. This client forwards the caller's token and the
    request's correlation id.
    """

    def __init__(
        self,
        base_url: str,
        verify_ssl: bool = True,
        timeout: float = 30.0,
        search_mode: str = "sparse",
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        if search_mode not in SEARCH_MODES:
            raise ValueError(f"search_mode must be one of {SEARCH_MODES}, not {search_mode!r}")
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            verify=verify_ssl,
            timeout=httpx.Timeout(timeout, connect=min(5.0, timeout)),
            transport=transport,
        )
        self._search_mode = search_mode

    async def aclose(self) -> None:
        await self._client.aclose()

    async def search(
        self, query: str, dataset_ids: list[str], k: int, token: str | None
    ) -> list[Chunk]:
        """The ``k`` best passages for ``query`` in ``dataset_ids``, best first."""
        body = {
            "query": query,
            "k": max(1, min(k, MAX_TOP_K)),
            "dataset_ids": dataset_ids,
            "search_mode": self._search_mode,
        }
        try:
            response = await self._client.post("search/", json=body, headers=forward_headers(token))
        except httpx.HTTPError as exc:
            raise CddError(
                f"CDD unreachable: {exc!r}",
                causes=[
                    unreachable_cause(CDD_SOURCE, "Cross-dataset discovery could not be reached.")
                ],
            ) from exc
        if response.status_code != 200:
            raise CddError(
                f"CDD answered HTTP {response.status_code}",
                status_code=response.status_code,
                causes=upstream_causes(response, CDD_SOURCE, "Cross-dataset discovery"),
            )
        try:
            results = response.json()["results"]
        except (ValueError, KeyError, TypeError) as exc:
            raise CddError(
                f"unexpected CDD payload: {response.text[:300]}",
                causes=[
                    unreachable_cause(
                        CDD_SOURCE,
                        "Cross-dataset discovery returned an unexpected answer.",
                        status_code=200,
                    )
                ],
            ) from exc
        return to_chunks(results)

    async def ping(self) -> str:
        """CDD's health endpoint, which needs no token."""
        try:
            response = await self._client.get("health")
        except httpx.HTTPError as exc:
            raise CddError(f"CDD unreachable: {exc!r}") from exc
        if response.status_code != 200:
            raise CddError(f"CDD answered HTTP {response.status_code}", response.status_code)
        return "CDD is running"
