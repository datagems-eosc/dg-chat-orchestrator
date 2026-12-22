"""Headers sent with every call to another DataGEMS service."""

import structlog

# Header the Gateway API uses to correlate a request across DataGEMS services
CORRELATION_HEADER = "x-tracking-correlation"


def forward_headers(token: str | None) -> dict[str, str]:
    """The caller's token and the request's correlation id, for a downstream call."""
    headers = {"accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    correlation_id = structlog.contextvars.get_contextvars().get("DGCorrelationId")
    if correlation_id:
        headers[CORRELATION_HEADER] = correlation_id
    return headers
