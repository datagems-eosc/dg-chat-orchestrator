"""Errors in the DataGEMS common error format (dg-feature-tracking#9).

Every 4XX and 5XX response has a JSON body with ``source``, ``code``, ``visibility``,
``message``, an optional ``context``, the request's ``correlationId``, and ``causes``:
the errors of the services this one called, flat and ordered from the closest
service to the origin (the last entry is the initial cause).

Error responses leave the platform, so they never contain stack traces, raw
exception text, connection strings, hosts, SQL, paths or tokens. Those go to the
logs, under the correlation id. The codes are listed in ``docs/docs/error-codes.md``.
"""

from enum import StrEnum
from typing import Any

import httpx
import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from chat_orchestrator.logging_setup import logger

SOURCE = "dg-chat-orchestrator"
GENERIC_MESSAGE = "Something went wrong while answering the question."
ERROR_FIELDS = ("source", "code", "visibility", "message")


class Visibility(StrEnum):
    USER = "user"
    SYSTEM = "system"


class ErrorCode(StrEnum):
    VALIDATION_ERROR = "VALIDATION_ERROR"
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    IDENTITY_PROVIDER_UNAVAILABLE = "IDENTITY_PROVIDER_UNAVAILABLE"
    HTTP_ERROR = "HTTP_ERROR"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    DATASET_NOT_ALLOWED = "DATASET_NOT_ALLOWED"
    DATASET_NOT_FOUND = "DATASET_NOT_FOUND"
    DATASET_NOT_READABLE = "DATASET_NOT_READABLE"
    NO_DATASET_READABLE = "NO_DATASET_READABLE"
    NO_DATASET_ALLOWED = "NO_DATASET_ALLOWED"
    GATEWAY_ERROR = "GATEWAY_ERROR"
    IDD_ERROR = "IDD_ERROR"
    LLM_UNAVAILABLE = "LLM_UNAVAILABLE"
    LLM_TIMEOUT = "LLM_TIMEOUT"
    ANSWER_TIMEOUT = "ANSWER_TIMEOUT"
    UPSTREAM_ERROR = "UPSTREAM_ERROR"


def correlation_id() -> str | None:
    """The current request's correlation id, bound by the request middleware."""
    return structlog.contextvars.get_contextvars().get("DGCorrelationId")


def error_object(
    code: str,
    message: str,
    *,
    visibility: Visibility = Visibility.SYSTEM,
    context: dict[str, Any] | None = None,
    causes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """An error object of this service, ready to be returned or listed."""
    error: dict[str, Any] = {
        "source": SOURCE,
        "code": str(code),
        "visibility": str(visibility),
        "message": message,
    }
    if context:
        error["context"] = context
    cid = correlation_id()
    if cid:
        error["correlationId"] = cid
    error["causes"] = causes or []
    return error


def upstream_causes(response: httpx.Response, source: str, label: str) -> list[dict[str, Any]]:
    """The ``causes`` entries for a failed call to another service.

    A body in the common format is forwarded as it came, with the response's
    ``statusCode`` added and its own ``causes`` listed after it. Anything else is
    replaced by an ``UPSTREAM_ERROR`` entry: an unknown body is never copied, as it
    may hold internal information.
    """
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict) and all(isinstance(body.get(f), str | int) for f in ERROR_FIELDS):
        entry = {"statusCode": response.status_code}
        entry.update({k: v for k, v in body.items() if k != "causes"})
        nested = body.get("causes")
        return (
            [entry, *(c for c in nested if isinstance(c, dict))]
            if isinstance(nested, list)
            else [entry]
        )
    return [
        unreachable_cause(
            source,
            f"{label} answered HTTP {response.status_code}.",
            status_code=response.status_code,
        )
    ]


def unreachable_cause(
    source: str, message: str, *, status_code: int | None = None
) -> dict[str, Any]:
    """A ``causes`` entry for a service that gave no error object (or no answer)."""
    entry: dict[str, Any] = {}
    if status_code is not None:
        entry["statusCode"] = status_code
    entry.update(
        source=source,
        code=str(ErrorCode.UPSTREAM_ERROR),
        visibility=str(Visibility.SYSTEM),
        message=message,
    )
    return entry


class ServiceError(Exception):
    """A request this service cannot complete. Becomes an error response."""

    def __init__(
        self,
        status_code: int,
        code: ErrorCode,
        message: str,
        *,
        visibility: Visibility = Visibility.SYSTEM,
        context: dict[str, Any] | None = None,
        causes: list[dict[str, Any]] | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.visibility = visibility
        self.context = context
        self.causes = causes or []

    def body(self) -> dict[str, Any]:
        return error_object(
            self.code,
            self.message,
            visibility=self.visibility,
            context=self.context,
            causes=self.causes,
        )


# HTTP errors raised by the framework or by auth.py, by status
_HTTP_ERRORS: dict[int, tuple[ErrorCode, Visibility, str]] = {
    401: (ErrorCode.UNAUTHORIZED, Visibility.USER, "You need to sign in to ask questions."),
    403: (ErrorCode.FORBIDDEN, Visibility.USER, "You are not allowed to ask questions."),
    404: (ErrorCode.NOT_FOUND, Visibility.SYSTEM, "There is no such endpoint."),
    405: (ErrorCode.METHOD_NOT_ALLOWED, Visibility.SYSTEM, "This method is not allowed here."),
    503: (
        ErrorCode.IDENTITY_PROVIDER_UNAVAILABLE,
        Visibility.SYSTEM,
        "The sign-in service could not be reached to check the token.",
    ),
}


def error_response(
    status_code: int, body: dict[str, Any], headers: dict[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=body, headers=headers)


async def _service_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ServiceError)
    logger.warning(
        "Request failed", status=exc.status_code, code=str(exc.code), causes=len(exc.causes)
    )
    return error_response(exc.status_code, exc.body())


async def _http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    code, visibility, message = _HTTP_ERRORS.get(
        exc.status_code, (ErrorCode.HTTP_ERROR, Visibility.SYSTEM, "The request failed.")
    )
    # auth.py's details ("Token expired", "Missing bearer token") are safe to keep
    context = {"reason": exc.detail} if exc.status_code in (401, 403) and exc.detail else None
    return error_response(
        exc.status_code,
        error_object(code, message, visibility=visibility, context=context),
        headers=getattr(exc, "headers", None),
    )


async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    # Field and message only: the input itself is not echoed back
    errors = [
        {
            "field": ".".join(str(part) for part in error.get("loc", ())[1:]) or "body",
            "message": error.get("msg", "invalid value"),
        }
        for error in exc.errors()
    ]
    return error_response(
        422,
        error_object(
            ErrorCode.VALIDATION_ERROR,
            "The request is not valid.",
            visibility=Visibility.USER,
            context={"errors": errors},
        ),
    )


def internal_error_response() -> JSONResponse:
    """The response for an unexpected exception. Details stay in the logs."""
    return error_response(500, error_object(ErrorCode.INTERNAL_ERROR, GENERIC_MESSAGE))


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ServiceError, _service_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
