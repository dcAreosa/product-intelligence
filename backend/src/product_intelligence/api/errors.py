"""Shared structured API error contract and validation detail formatting."""

from __future__ import annotations

import re
from typing import Literal

from fastapi import status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field

ApiErrorCode = Literal[
    "bad_request",
    "authentication_required",
    "authorization_forbidden",
    "not_found",
    "conflict",
    "validation_error",
    "rate_limited",
    "service_unavailable",
    "query_timeout",
    "internal_error",
]

REQUEST_ID_HEADER = "X-Request-ID"
_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

_STATUS_TO_CODE: dict[int, ApiErrorCode] = {
    status.HTTP_400_BAD_REQUEST: "bad_request",
    status.HTTP_401_UNAUTHORIZED: "authentication_required",
    status.HTTP_403_FORBIDDEN: "authorization_forbidden",
    status.HTTP_404_NOT_FOUND: "not_found",
    status.HTTP_409_CONFLICT: "conflict",
    status.HTTP_422_UNPROCESSABLE_CONTENT: "validation_error",
    status.HTTP_429_TOO_MANY_REQUESTS: "rate_limited",
    status.HTTP_503_SERVICE_UNAVAILABLE: "service_unavailable",
    status.HTTP_504_GATEWAY_TIMEOUT: "query_timeout",
}


class ApiValidationErrorItem(BaseModel):
    """Sanitized single validation error item without echoing raw secret inputs."""

    loc: list[str] = Field(default_factory=list)
    message: str
    type: str


class ApiErrorResponse(BaseModel):
    """Unified machine-readable and human-readable HTTP error payload."""

    detail: str
    code: ApiErrorCode
    request_id: str | None = None
    errors: list[ApiValidationErrorItem] | None = None


def sanitize_request_id(raw: str | None) -> str | None:
    """Return a validated correlation ID or None if missing/unsafe."""
    if not raw:
        return None
    cleaned = raw.strip()
    return cleaned if _SAFE_REQUEST_ID_RE.match(cleaned) else None


def code_for_status(status_code: int) -> ApiErrorCode:
    """Map an HTTP status code to a stable machine-readable ApiErrorCode."""
    return _STATUS_TO_CODE.get(
        status_code,
        "internal_error" if status_code >= 500 else "bad_request",
    )


def format_validation_errors(
    exc: RequestValidationError,
) -> tuple[str, list[ApiValidationErrorItem]]:
    """Build actionable validation error details without exposing input values."""
    items: list[ApiValidationErrorItem] = []
    summaries: list[str] = []
    for err in exc.errors():
        raw_loc = err.get("loc", ())
        loc_parts = [str(part) for part in raw_loc]
        message = str(err.get("msg", "Invalid value."))
        err_type = str(err.get("type", "value_error"))
        items.append(ApiValidationErrorItem(loc=loc_parts, message=message, type=err_type))
        field_label = ".".join(p for p in loc_parts if p not in {"body", "query", "path"})
        summaries.append(f"{field_label}: {message}" if field_label else message)

    summary = "; ".join(summaries[:5]) if summaries else "Request validation failed."
    if len(summaries) > 5:
        summary = f"{summary} (+{len(summaries) - 5} more)"
    return summary, items
