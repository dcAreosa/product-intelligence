"""Pure domain contracts, metrics semantics, and budgets for the Local AI Analyst."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Protocol

from product_intelligence.domain.auth import PrincipalContext
from product_intelligence.domain.comparison import METRIC_REGISTRY_BY_ID, WindowCoverageReport

AiToolName = Literal[
    "get_intelligence_context",
    "search_unified_products",
    "get_product_performance",
    "compare_products",
    "compare_periods",
    "compare_cohort",
    "get_channel_overview",
]

ALLOWED_AI_TOOLS: tuple[AiToolName, ...] = (
    "get_intelligence_context",
    "search_unified_products",
    "get_product_performance",
    "compare_products",
    "compare_periods",
    "compare_cohort",
    "get_channel_overview",
)

AiMetricStatus = Literal[
    "observed",
    "observed_zero",
    "not_observed",
    "ambiguous_identity",
    "withheld",
    "incompatible",
    "insufficient_evidence",
]

ALLOWED_AI_METRIC_STATUSES: frozenset[str] = frozenset(
    {
        "observed",
        "observed_zero",
        "not_observed",
        "ambiguous_identity",
        "withheld",
        "incompatible",
        "insufficient_evidence",
    }
)

AiCoverageStatus = Literal["complete", "partial", "outside_coverage"]

ALLOWED_AI_COVERAGE_STATUSES: frozenset[str] = frozenset(
    {"complete", "partial", "outside_coverage"}
)

AiChannel = Literal["gsc", "ga4", "ads"]
AiProviderKind = Literal["local_llama_cpp", "remote_api"]
AiDataOrigin = Literal["synthetic_eval_fixtures", "live_or_commercial_db"]
AiExecutionStatus = Literal[
    "completed",
    "partial",
    "refused",
    "failed",
    "timed_out",
    "cancelled",
]
AiToolErrorCode = Literal[
    "validation_error",
    "authorization_forbidden",
    "not_found",
    "incompatible_scope",
    "execution_timeout",
    "budget_exceeded",
    "execution_error",
]

DEFAULT_MAX_QUESTION_CHARS: int = 2000
DEFAULT_MAX_TOOL_CALLS: int = 4
DEFAULT_ANALYST_TIMEOUT_SECONDS: float = 90.0
DEFAULT_MAX_EVIDENCE_PAYLOAD_BYTES: int = 8192
DEFAULT_MAX_CUMULATIVE_EVIDENCE_TOKENS: int = 2200
DEFAULT_MAX_PROMPT_TOKENS: int = 4096
DEFAULT_MAX_COMPLETION_TOKENS: int = 768
DEFAULT_CONTEXT_WINDOW_TOKENS: int = 8192
MAX_AI_SEARCH_PAGE_SIZE: int = 25
MAX_AI_SEARCH_PAGE: int = 100
MAX_AI_COMPARISON_TARGETS: int = 5
MAX_AI_COHORT_EXPLICIT_TARGETS: int = 25
UNTRUSTED_TEXT_MAX_CHARS: int = 280

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CREDENTIAL_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"postgresql(?:\+\w+)?://[^\s\"'<>]+", re.IGNORECASE), "[REDACTED_DSN]"),
    (re.compile(r"\b(?:ck|cs)_[A-Za-z0-9]{8,}\b"), "[REDACTED_WOO_KEY]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{8,}", re.IGNORECASE), "Bearer [REDACTED_TOKEN]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"), "[REDACTED_API_KEY]"),
    (
        re.compile(
            r"[\"']?\b(?:consumer_key|consumer_secret|api_key|apikey|api_secret|access_token|"
            r"refresh_token|secret_key|client_secret|authorization|password|api_auth_tokens|"
            r"token)\b[\"']?\s*[:=]\s*(?:\"[^\"]+\"|'[^']+'|[^\s,;\"'<>]+)",
            re.IGNORECASE,
        ),
        "[REDACTED_SECRET]",
    ),
    (
        re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
        "[REDACTED_EMAIL]",
    ),
)


class LlmError(RuntimeError):
    """Base error raised by any provider-neutral LLM inference adapter."""


class LlmUnavailableError(LlmError):
    """Raised when the configured LLM inference provider cannot be reached or is disabled."""


class LlmRateLimitError(LlmUnavailableError):
    """Raised when the configured LLM provider rejects requests with rate/quota throttling."""


class LlmCapabilityError(LlmError):
    """Raised when the configured LLM provider lacks required or verified capabilities."""


class LlmTimeoutError(LlmError):
    """Raised when LLM inference or orchestration exceeds its execution time budget."""


class LlmMalformedResponseError(LlmError):
    """Raised when the LLM inference provider returns invalid JSON or malformed tool calls."""


class LlmCancelledError(LlmError):
    """Raised when an in-flight AI analyst execution is cancelled."""


# Backwards-compatible aliases retained for existing callers/tests.
LocalLlmError = LlmError
LocalLlmUnavailableError = LlmUnavailableError
LocalLlmCapabilityError = LlmCapabilityError
LocalLlmTimeoutError = LlmTimeoutError
LocalLlmMalformedResponseError = LlmMalformedResponseError
LocalLlmCancelledError = LlmCancelledError


def redact_sensitive_text(text: str) -> str:
    """Strip credentials, DSNs, tokens, and email addresses from text."""
    cleaned = _CONTROL_CHARS_RE.sub(" ", text)
    for pattern, replacement in _CREDENTIAL_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def sanitize_untrusted_text(
    raw: str | None,
    *,
    max_chars: int = UNTRUSTED_TEXT_MAX_CHARS,
) -> str | None:
    """Sanitize external catalog/analytics text and prevent delimiter breakout."""
    if raw is None:
        return None
    cleaned = redact_sensitive_text(raw)
    cleaned = cleaned.replace("<untrusted_data>", "[untrusted_data]").replace(
        "</untrusted_data>", "[/untrusted_data]"
    )
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > max_chars:
        cleaned = cleaned[: max(0, max_chars - 3)].rstrip() + "..."
    return cleaned


def wrap_untrusted_data(raw: str | None, *, max_chars: int = UNTRUSTED_TEXT_MAX_CHARS) -> str:
    """Wrap sanitized untrusted catalog/analytics text in explicit data delimiters."""
    sanitized = sanitize_untrusted_text(raw, max_chars=max_chars)
    if sanitized is None:
        return "<untrusted_data></untrusted_data>"
    return f"<untrusted_data>{sanitized}</untrusted_data>"


def estimate_tokens(text: str) -> int:
    """Conservatively estimate prompt/evidence tokens from UTF-8 byte length (~4 bytes/token)."""
    if not text:
        return 0
    return max(1, math.ceil(len(text.encode("utf-8")) / 4.0))


def metric_unit_from_registry(metric_id: str, fallback: str = "count") -> str:
    """Resolve canonical metric unit from METRIC_REGISTRY without duplicating definitions."""
    entry = METRIC_REGISTRY_BY_ID.get(metric_id)
    if entry is None:
        return fallback
    return entry.unit


def format_decimal_exact(value: Decimal | None) -> str | None:
    """Format Decimal deterministically preserving full precision without scientific notation."""
    if value is None:
        return None
    normalized = format(value, "f")
    if "." in normalized:
        trimmed = normalized.rstrip("0").rstrip(".")
        if trimmed == "-0":
            return "0"
        return trimmed or "0"
    return normalized


def build_ai_metric_value(
    *,
    metric_id: str,
    raw_value: Decimal | float | int | None,
    status: AiMetricStatus,
    unit: str | None = None,
    currency_code: str | None = None,
    note: str | None = None,
) -> AiMetricValue:
    """Create an AiMetricValue enforcing that non-observed states never emit zero."""
    resolved_unit = unit or metric_unit_from_registry(metric_id)
    if status not in ("observed", "observed_zero"):
        return AiMetricValue(
            metric_id=metric_id,
            value=None,
            unit=resolved_unit,
            status=status,
            currency_code=currency_code,
            note=note,
        )

    if raw_value is None:
        return AiMetricValue(
            metric_id=metric_id,
            value=None,
            unit=resolved_unit,
            status="not_observed",
            currency_code=currency_code,
            note=note,
        )

    is_zero = (
        (raw_value == 0)
        if isinstance(raw_value, int)
        else (
            raw_value == Decimal("0") if isinstance(raw_value, Decimal) else abs(raw_value) == 0.0
        )
    )
    final_status: AiMetricStatus = "observed_zero" if is_zero else "observed"
    normalized_val: str | float | int | None
    if isinstance(raw_value, Decimal):
        normalized_val = format_decimal_exact(raw_value)
    elif isinstance(raw_value, float):
        normalized_val = 0.0 if is_zero else round(raw_value, 6)
    else:
        normalized_val = raw_value
    return AiMetricValue(
        metric_id=metric_id,
        value=normalized_val,
        unit=resolved_unit,
        status=final_status,
        currency_code=currency_code,
        note=note,
    )


def coverage_status_from_counts(*, requested_days: int, covered_days: int) -> AiCoverageStatus:
    """Compute window coverage status strictly independently of metric validity."""
    if requested_days <= 0 or covered_days <= 0:
        return "outside_coverage"
    if covered_days >= requested_days:
        return "complete"
    return "partial"


@dataclass(frozen=True, slots=True)
class AiMetricValue:
    """Normalized AI-facing metric preserving exact zero vs missing/withheld semantics."""

    metric_id: str
    value: str | float | int | None
    unit: str
    status: AiMetricStatus
    currency_code: str | None = None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class AiWindowCoverage:
    """Explicit reporting-window coverage metadata independent of AiMetricStatus."""

    source_system: str
    status: AiCoverageStatus
    requested_from: date | None
    requested_to: date | None
    covered_from: date | None = None
    covered_to: date | None = None
    requested_days: int = 0
    covered_days: int = 0
    uncovered_days: int = 0
    note: str | None = None

    @classmethod
    def from_window_report_slice(
        cls,
        *,
        source_system: str,
        report: WindowCoverageReport,
        covered_from: date | None,
        covered_to: date | None,
        covered_days: int,
        note: str | None = None,
    ) -> AiWindowCoverage:
        """Build AiWindowCoverage from domain WindowCoverageReport slice dates."""
        requested_days = report.requested_days
        bounded_covered = max(0, min(covered_days, requested_days))
        return cls(
            source_system=source_system,
            status=coverage_status_from_counts(
                requested_days=requested_days,
                covered_days=bounded_covered,
            ),
            requested_from=report.requested_from,
            requested_to=report.requested_to,
            covered_from=covered_from,
            covered_to=covered_to,
            requested_days=requested_days,
            covered_days=bounded_covered,
            uncovered_days=max(0, requested_days - bounded_covered),
            note=note,
        )


@dataclass(frozen=True, slots=True)
class AiSourceProvenance:
    """Explicit source, property/account, timezone, currency, and freshness metadata."""

    source_system: str
    source_code: str
    property_or_account_code: str | None = None
    time_zone: str | None = None
    currency_code: str | None = None
    last_import_at: datetime | None = None
    latest_data_date: date | None = None
    is_synthetic: bool = False
    freshness_note: str | None = None


@dataclass(frozen=True, slots=True)
class AiToolDefinition:
    """Read-only analytical tool schema advertised to the local LLM."""

    name: AiToolName
    description: str
    parameters_json_schema: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class AiToolExecutionRecord:
    """Audit record of one validated/rejected AI analyst tool execution."""

    call_id: str
    tool_name: str
    arguments: Mapping[str, object]
    status: Literal["ok", "error"]
    error_code: AiToolErrorCode | None = None
    error_message: str | None = None
    payload_bytes: int = 0
    estimated_tokens: int = 0
    duration_ms: float = 0.0
    compacted: bool = False


@dataclass(frozen=True, slots=True)
class AiEvidencePayload:
    """Deterministic, byte-bounded normalized tool evidence ready for prompt injection."""

    tool_name: AiToolName
    call_id: str
    data: Mapping[str, object]
    provenance: tuple[AiSourceProvenance, ...]
    coverages: tuple[AiWindowCoverage, ...]
    limitations: tuple[str, ...]
    supporting_metrics: tuple[AiSupportingMetricRef, ...]
    serialized_json: str
    payload_bytes: int
    estimated_tokens: int
    compacted: bool = False


@dataclass(frozen=True, slots=True)
class AiSupportingMetricRef:
    """Structured citation tying an analytical statement back to a normalized tool metric."""

    tool_call_id: str
    source_code: str
    metric_id: str
    value: str | float | int | None
    unit: str
    status: AiMetricStatus
    coverage_status: AiCoverageStatus | None = None
    canonical_product_id: int | None = None
    currency_code: str | None = None


@dataclass(frozen=True, slots=True)
class AiTokenBudgetUsage:
    """Explicit local estimates and optional provider-reported token usage."""

    evidence_tokens_used: int
    evidence_tokens_limit: int
    prompt_tokens_estimated: int
    prompt_tokens_limit: int
    completion_tokens_limit: int
    context_window_tokens: int
    estimated_prompt_tokens_cumulative: int = 0
    provider_prompt_tokens: int | None = None
    provider_completion_tokens: int | None = None
    provider_cached_prompt_tokens: int | None = None
    provider_reasoning_tokens: int | None = None
    provider_total_tokens: int | None = None
    provider_usage_reported_turns: int = 0
    inference_turns: int = 0


SYNTHETIC_DEMO_SOURCE_CODES: frozenset[str] = frozenset({"demo_store_eu", "demo_store_us"})
SYNTHETIC_DEMO_GSC_PROPERTIES: frozenset[str] = frozenset({"demo-gsc-eu", "demo-gsc-us"})
SYNTHETIC_DEMO_GA4_PROPERTIES: frozenset[str] = frozenset(
    {"demo-ga4-eu", "demo-ga4-eu-usd-legacy", "demo-ga4-us"}
)
SYNTHETIC_DEMO_ADS_ACCOUNTS: frozenset[str] = frozenset({"demo-ads-eu", "demo-ads-us"})


@dataclass(frozen=True, slots=True)
class AiMcpDataExposurePolicy:
    """Trusted server-side boundary governing MCP exposure of commercial vs synthetic data."""

    allow_real_data: bool = False
    synthetic_source_codes: frozenset[str] = SYNTHETIC_DEMO_SOURCE_CODES
    synthetic_gsc_properties: frozenset[str] = SYNTHETIC_DEMO_GSC_PROPERTIES
    synthetic_ga4_properties: frozenset[str] = SYNTHETIC_DEMO_GA4_PROPERTIES
    synthetic_ads_accounts: frozenset[str] = SYNTHETIC_DEMO_ADS_ACCOUNTS

    @property
    def _all_synthetic_codes(self) -> frozenset[str]:
        return (
            self.synthetic_source_codes
            | self.synthetic_gsc_properties
            | self.synthetic_ga4_properties
            | self.synthetic_ads_accounts
        )

    def clamp_principal(self, principal: PrincipalContext) -> PrincipalContext:
        """Restrict a principal to read-only access, no sync trigger, and synthetic scopes."""
        if self.allow_real_data:
            if principal.read_only and not principal.can_trigger_sync:
                return principal
            return replace(principal, read_only=True, can_trigger_sync=False)
        sources = (
            self.synthetic_source_codes
            if principal.allow_all_scopes
            else (principal.allowed_source_codes & self.synthetic_source_codes)
        )
        gsc = (
            self.synthetic_gsc_properties
            if principal.allow_all_scopes
            else (principal.allowed_gsc_properties & self.synthetic_gsc_properties)
        )
        ga4 = (
            self.synthetic_ga4_properties
            if principal.allow_all_scopes
            else (principal.allowed_ga4_properties & self.synthetic_ga4_properties)
        )
        ads = (
            self.synthetic_ads_accounts
            if principal.allow_all_scopes
            else (principal.allowed_ads_accounts & self.synthetic_ads_accounts)
        )
        return replace(
            principal,
            allowed_source_codes=sources,
            allowed_gsc_properties=gsc,
            allowed_ga4_properties=ga4,
            allowed_ads_accounts=ads,
            allow_all_scopes=False,
            read_only=True,
            can_trigger_sync=False,
        )

    def validate_tool_arguments(self, arguments: Mapping[str, object]) -> tuple[bool, str | None]:
        """Reject explicit non-synthetic scope requests or policy-override keys at MCP entry."""
        if self.allow_real_data:
            return True, None
        scope_checks: tuple[tuple[str, frozenset[str]], ...] = (
            ("source_code", self.synthetic_source_codes),
            ("gsc_property_code", self.synthetic_gsc_properties),
            ("ga4_property_code", self.synthetic_ga4_properties),
            ("ads_account_code", self.synthetic_ads_accounts),
        )
        for field_name, allowed_codes in scope_checks:
            raw_value = arguments.get(field_name)
            if raw_value is not None and (
                not isinstance(raw_value, str) or raw_value not in allowed_codes
            ):
                return (
                    False,
                    "MCP access to real commercial data is disabled "
                    f"(AI_MCP_ALLOW_REAL_DATA=false); '{field_name}'={raw_value!r} is not an "
                    "authorized synthetic demo scope.",
                )
        account_or_prop = arguments.get("code")
        if account_or_prop is None:
            account_or_prop = arguments.get("account_or_property_code")
        if account_or_prop is not None:
            channel = arguments.get("channel")
            channel_allowed = {
                "gsc": self.synthetic_gsc_properties,
                "ga4": self.synthetic_ga4_properties,
                "ads": self.synthetic_ads_accounts,
            }.get(channel if isinstance(channel, str) else "")
            if channel_allowed is not None and (
                not isinstance(account_or_prop, str) or account_or_prop not in channel_allowed
            ):
                return (
                    False,
                    "MCP access to real commercial data is disabled "
                    f"(AI_MCP_ALLOW_REAL_DATA=false); {channel} scope {account_or_prop!r} "
                    "is not an authorized synthetic demo scope.",
                )
        return True, None

    def verify_output_payload(self, payload: AiEvidencePayload) -> tuple[bool, str | None]:
        """Fail closed at output if any provenance or metric reference leaves synthetic scopes."""
        if self.allow_real_data:
            return True, None
        for prov in payload.provenance:
            if prov.source_system == "woocommerce":
                ok = prov.source_code in self.synthetic_source_codes and (
                    prov.property_or_account_code is None
                    or prov.property_or_account_code in self.synthetic_source_codes
                )
            elif prov.source_system == "gsc":
                prop_code = prov.property_or_account_code or prov.source_code
                allowed_gsc_sources = self.synthetic_source_codes | self.synthetic_gsc_properties
                ok = (
                    prop_code in self.synthetic_gsc_properties
                    and prov.source_code in allowed_gsc_sources
                )
            elif prov.source_system == "ga4":
                prop_code = prov.property_or_account_code or prov.source_code
                allowed_ga4_sources = self.synthetic_source_codes | self.synthetic_ga4_properties
                ok = (
                    prop_code in self.synthetic_ga4_properties
                    and prov.source_code in allowed_ga4_sources
                )
            elif prov.source_system in {"google_ads", "ads"}:
                acct_code = prov.property_or_account_code or prov.source_code
                allowed_ads_sources = self.synthetic_source_codes | self.synthetic_ads_accounts
                ok = (
                    acct_code in self.synthetic_ads_accounts
                    and prov.source_code in allowed_ads_sources
                )
            else:
                return (
                    False,
                    "MCP output withheld: unrecognized provenance source_system "
                    f"{prov.source_system!r} under synthetic-only policy.",
                )
            if not ok:
                return (
                    False,
                    "MCP output withheld: non-synthetic provenance detected "
                    f"({prov.source_system}:{prov.source_code}/"
                    f"{prov.property_or_account_code}) while AI_MCP_ALLOW_REAL_DATA=false.",
                )
        for metric in payload.supporting_metrics:
            if metric.source_code not in self._all_synthetic_codes:
                return (
                    False,
                    "MCP output withheld: non-synthetic supporting metric scope "
                    f"{metric.source_code!r} while AI_MCP_ALLOW_REAL_DATA=false.",
                )
        return True, None


@dataclass(frozen=True, slots=True)
class AiRemoteExecutionPolicy:
    """Server-side trust boundary governing remote LLM transmission of commercial data."""

    data_origin: AiDataOrigin = "live_or_commercial_db"
    allow_remote: bool = False
    allow_real_data_remote: bool = False


@dataclass(frozen=True, slots=True)
class AiAnalystLimits:
    """Bounded safety and resource budget policy for AI analyst orchestration."""

    max_question_chars: int = DEFAULT_MAX_QUESTION_CHARS
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS
    max_execution_seconds: float = DEFAULT_ANALYST_TIMEOUT_SECONDS
    max_evidence_payload_bytes: int = DEFAULT_MAX_EVIDENCE_PAYLOAD_BYTES
    max_cumulative_evidence_tokens: int = DEFAULT_MAX_CUMULATIVE_EVIDENCE_TOKENS
    max_prompt_tokens: int = DEFAULT_MAX_PROMPT_TOKENS
    max_completion_tokens: int = DEFAULT_MAX_COMPLETION_TOKENS
    context_window_tokens: int = DEFAULT_CONTEXT_WINDOW_TOKENS


@dataclass(frozen=True, slots=True)
class AiAnalystQuestionRequest:
    """Validated user question plus trusted analytical context from caller/UI."""

    question: str
    source_code: str | None = None
    canonical_product_id: int | None = None
    gsc_property_code: str | None = None
    ga4_property_code: str | None = None
    ads_account_code: str | None = None
    date_from: date | None = None
    date_to: date | None = None


@dataclass(frozen=True, slots=True)
class AiAnalystResult:
    """Final structured, evidence-linked response returned by AiAnalystService."""

    answer: str
    execution_status: AiExecutionStatus
    executed_tools: tuple[AiToolExecutionRecord, ...]
    sources_consulted: tuple[AiSourceProvenance, ...]
    periods_analyzed: tuple[AiWindowCoverage, ...]
    supporting_metrics: tuple[AiSupportingMetricRef, ...]
    quality_warnings: tuple[str, ...]
    limitations: tuple[str, ...]
    budget: AiTokenBudgetUsage
    model_id: str | None = None
    provider_name: str | None = None


@dataclass(frozen=True, slots=True)
class LlmProposedToolCall:
    """Tool invocation proposed by the model during a completion turn."""

    call_id: str
    tool_name: str
    arguments: Mapping[str, object]
    raw_arguments: str | None = None
    parse_error: str | None = None


@dataclass(frozen=True, slots=True)
class AiChatMessage:
    """Framework- and provider-neutral chat turn message passed to LlmClient."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_calls: tuple[LlmProposedToolCall, ...] = ()
    tool_call_id: str | None = None
    name: str | None = None
    metadata: Mapping[str, object] = field(default_factory=dict[str, object])


@dataclass(frozen=True, slots=True)
class LlmProviderCapabilities:
    """Explicit capability and trust-boundary metadata for an LLM inference provider."""

    provider_kind: AiProviderKind | Literal["unknown"] = "unknown"
    supports_tool_calling: bool | None = None
    supports_structured_outputs: bool | None = None
    max_context_tokens: int | None = None
    is_remote: bool = False


@dataclass(frozen=True, slots=True)
class LlmCompletionResponse:
    """Structured completion response returned by LlmClient."""

    content: str | None
    tool_calls: tuple[LlmProposedToolCall, ...] = ()
    finish_reason: str = "stop"
    model_id: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cached_prompt_tokens: int | None = None
    reasoning_tokens: int | None = None
    provider_response_id: str | None = None
    metadata: Mapping[str, object] = field(default_factory=dict[str, object])


class LlmClient(Protocol):
    """Provider-neutral injectable port for bounded tool-calling LLM inference."""

    @property
    def provider_name(self) -> str:
        """Human-readable inference provider adapter identifier."""
        ...

    @property
    def capabilities(self) -> LlmProviderCapabilities:
        """Explicit, fail-closed capability metadata for this provider."""
        ...

    async def chat_completion(
        self,
        *,
        messages: Sequence[AiChatMessage],
        tools: Sequence[AiToolDefinition],
        max_tokens: int,
        temperature: float = 0.0,
        timeout_seconds: float = 30.0,
    ) -> LlmCompletionResponse:
        """Execute one bounded chat completion turn with tool definitions."""
        ...


LocalLlmClient = LlmClient
