"""Error classification, bounded backoff, and diagnostic sanitization for sync execution."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from product_intelligence.domain.ads import (
    AdsConfigurationError,
    AdsNotFoundError,
    AdsTransportError,
    AdsValidationError,
)
from product_intelligence.domain.analytics import (
    AnalyticsNotFoundError,
    AnalyticsValidationError,
)
from product_intelligence.domain.ga4_connector import (
    Ga4ConfigurationError,
    Ga4TransportError,
)
from product_intelligence.domain.gsc import (
    GscConflictError,
    GscNotFoundError,
    GscValidationError,
)
from product_intelligence.domain.gsc_auth import (
    GscConfigurationError,
    GscTransportError,
)
from product_intelligence.domain.products import ProductValidationError
from product_intelligence.domain.sync import (
    SyncAttemptStatus,
    SyncFenceViolationError,
    SyncLockConflictError,
    SyncValidationError,
)
from product_intelligence.domain.woocommerce import WooCommerceTransportError

SyncErrorCategory = Literal[
    "lock_contention",
    "stale_ownership",
    "attention_required",
    "rate_limited",
    "transient_transport",
    "permanent_validation",
    "unexpected_runtime",
]

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-+/=]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(basic\s+)[A-Za-z0-9._\-+/=]+"), r"\1[REDACTED]"),
    (
        re.compile(
            r"(?i)((?:consumer_key|consumer_secret|client_secret|access_token|refresh_token|"
            r"api_key|token|password|secret|authorization)\s*[=:]\s*)[^\s,&;\"']+"
        ),
        r"\1[REDACTED]",
    ),
    (re.compile(r"\b(?:ck|cs)_[0-9a-fA-F]{16,}\b"), "[REDACTED_WC_KEY]"),
    (re.compile(r"\bya29\.[A-Za-z0-9_\-]{20,}\b"), "[REDACTED_OAUTH_TOKEN]"),
    (
        re.compile(r"-----BEGIN [A-Z ]+ PRIVATE KEY-----[\s\S]*?-----END [A-Z ]+ PRIVATE KEY-----"),
        "[REDACTED_KEY]",
    ),
)

_RETRY_AFTER_RE = re.compile(r"(?i)retry[-_ ]after\s*[=:]\s*(\d+)")
_HTTP_STATUS_RE = re.compile(r"\bHTTP\s+(\d{3})\b", re.IGNORECASE)

MAX_DIAGNOSTIC_LENGTH = 480


_BODY_CUTOFF_RE = re.compile(r"(?:\s*[\{\[]\s*\"|\s*<(?:!doctype|html|body|head)\b)", re.IGNORECASE)


def sanitize_error_summary(raw_message: str, *, max_length: int = MAX_DIAGNOSTIC_LENGTH) -> str:
    """Construct a safe diagnostic summary: strip raw response bodies, redact secrets, truncate."""
    cleaned = " ".join((raw_message or "").split())
    body_match = _BODY_CUTOFF_RE.search(cleaned)
    if body_match is not None and body_match.start() >= 12:
        cleaned = f"{cleaned[: body_match.start()].rstrip(' :;-')} [response body omitted]"
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    if len(cleaned) > max_length:
        cleaned = f"{cleaned[: max_length - 3].rstrip()}..."
    return cleaned or "Synchronization execution failed."


def _extract_retry_after_seconds(message: str) -> int | None:
    match = _RETRY_AFTER_RE.search(message)
    if not match:
        return None
    try:
        seconds = int(match.group(1))
    except ValueError:
        return None
    return max(10, min(seconds, 3600))


def _extract_http_status(message: str) -> int | None:
    match = _HTTP_STATUS_RE.search(message)
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def compute_retry_delay_seconds(
    *,
    attempt: int,
    base_delay_seconds: int = 60,
    max_delay_seconds: int = 1800,
    retry_after_seconds: int | None = None,
) -> int:
    """Compute bounded exponential backoff, honoring Retry-After when present."""
    exp_delay = base_delay_seconds * (2 ** max(0, attempt - 1))
    if retry_after_seconds is not None:
        return max(10, min(max(retry_after_seconds, exp_delay), max_delay_seconds))
    return max(10, min(exp_delay, max_delay_seconds))


@dataclass(frozen=True, slots=True)
class SyncErrorClassification:
    """Normalized classification guiding worker retry, backoff, and state reporting."""

    category: SyncErrorCategory
    error_code: str
    error_summary: str
    retryable: bool
    consume_attempt: bool
    retry_delay_seconds: int
    attempt_status: SyncAttemptStatus


def classify_sync_error(
    exc: BaseException,
    *,
    attempt: int = 1,
    base_delay_seconds: int = 60,
    lock_defer_seconds: int = 30,
) -> SyncErrorClassification:
    """Classify an execution exception without leaking secrets or multiplying retries."""
    raw_msg = str(exc)
    sanitized = sanitize_error_summary(raw_msg)

    if isinstance(exc, SyncLockConflictError):
        return SyncErrorClassification(
            category="lock_contention",
            error_code="lock_contention_deferred",
            error_summary=sanitized,
            retryable=True,
            consume_attempt=False,
            retry_delay_seconds=max(5, lock_defer_seconds),
            attempt_status="aborted",
        )

    if isinstance(exc, SyncFenceViolationError):
        return SyncErrorClassification(
            category="stale_ownership",
            error_code="fence_violation",
            error_summary=sanitized,
            retryable=False,
            consume_attempt=True,
            retry_delay_seconds=0,
            attempt_status="aborted",
        )

    if isinstance(
        exc,
        (
            Ga4ConfigurationError,
            GscConfigurationError,
            AdsConfigurationError,
        ),
    ):
        return SyncErrorClassification(
            category="attention_required",
            error_code="configuration_error",
            error_summary=sanitized,
            retryable=False,
            consume_attempt=True,
            retry_delay_seconds=0,
            attempt_status="attention_required",
        )

    http_status = _extract_http_status(raw_msg)
    lower_msg = raw_msg.lower()
    if http_status in (401, 403) or any(
        marker in lower_msg
        for marker in (
            "invalid_grant",
            "unauthorized",
            "authentication failed",
            "token expired",
            "permission denied",
            "missing credentials",
        )
    ):
        return SyncErrorClassification(
            category="attention_required",
            error_code="auth_attention_required",
            error_summary=sanitized,
            retryable=False,
            consume_attempt=True,
            retry_delay_seconds=0,
            attempt_status="attention_required",
        )

    if http_status == 429 or "rate limit" in lower_msg or "too many requests" in lower_msg:
        retry_after = _extract_retry_after_seconds(raw_msg)
        return SyncErrorClassification(
            category="rate_limited",
            error_code="rate_limited",
            error_summary=sanitized,
            retryable=True,
            consume_attempt=True,
            retry_delay_seconds=compute_retry_delay_seconds(
                attempt=attempt,
                base_delay_seconds=base_delay_seconds,
                retry_after_seconds=retry_after,
            ),
            attempt_status="failed",
        )

    if isinstance(
        exc,
        (
            WooCommerceTransportError,
            Ga4TransportError,
            GscTransportError,
            AdsTransportError,
            TimeoutError,
            ConnectionError,
        ),
    ):
        return SyncErrorClassification(
            category="transient_transport",
            error_code="transport_error",
            error_summary=sanitized,
            retryable=True,
            consume_attempt=True,
            retry_delay_seconds=compute_retry_delay_seconds(
                attempt=attempt,
                base_delay_seconds=base_delay_seconds,
            ),
            attempt_status="failed",
        )

    if isinstance(
        exc,
        (
            SyncValidationError,
            ProductValidationError,
            AnalyticsValidationError,
            AnalyticsNotFoundError,
            GscValidationError,
            GscConflictError,
            GscNotFoundError,
            AdsValidationError,
            AdsNotFoundError,
            ValueError,
        ),
    ):
        return SyncErrorClassification(
            category="permanent_validation",
            error_code="validation_error",
            error_summary=sanitized,
            retryable=False,
            consume_attempt=True,
            retry_delay_seconds=0,
            attempt_status="failed",
        )

    return SyncErrorClassification(
        category="unexpected_runtime",
        error_code=f"runtime_{type(exc).__name__.lower()}"[:64],
        error_summary=sanitized,
        retryable=False,
        consume_attempt=True,
        retry_delay_seconds=0,
        attempt_status="failed",
    )
