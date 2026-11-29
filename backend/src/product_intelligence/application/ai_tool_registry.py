"""Strict, principal-scoped 7-tool registry for the Local AI Analyst."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from time import monotonic
from typing import Literal, Self, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from product_intelligence.application.ads_queries import AdsQueryService
from product_intelligence.application.ai_evidence_normalizer import (
    AiEvidenceNormalizer,
    ChannelOverviewBundle,
    ProductPerformanceBundle,
)
from product_intelligence.application.analytics_queries import AnalyticsQueryService
from product_intelligence.application.gsc_queries import GscQueryService
from product_intelligence.application.intelligence_service import (
    IntelligenceSortField,
    SortDirection,
    UnifiedIntelligenceService,
)
from product_intelligence.domain.ads import AdsNotFoundError, AdsValidationError
from product_intelligence.domain.ai_analyst import (
    ALLOWED_AI_TOOLS,
    MAX_AI_COHORT_EXPLICIT_TARGETS,
    MAX_AI_COMPARISON_TARGETS,
    MAX_AI_SEARCH_PAGE,
    MAX_AI_SEARCH_PAGE_SIZE,
    AiChannel,
    AiEvidencePayload,
    AiToolDefinition,
    AiToolErrorCode,
    AiToolName,
    redact_sensitive_text,
)
from product_intelligence.domain.analytics import AnalyticsNotFoundError, AnalyticsValidationError
from product_intelligence.domain.auth import AnalyticalAuthorizationError, PrincipalContext
from product_intelligence.domain.comparison import METRIC_REGISTRY_BY_ID
from product_intelligence.domain.gsc import GscNotFoundError, GscValidationError
from product_intelligence.domain.intelligence import (
    CohortFilterCriteria,
    CohortKind,
    ComparisonProductTarget,
)
from product_intelligence.domain.policies import (
    AnalyticalTimeoutError,
    AnalyticalWindowPolicy,
    validate_inclusive_date_window,
)


class _StrictToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class GetIntelligenceContextArgs(_StrictToolArgs):
    """Retrieve available catalog sources, compatible GSC/GA4/Ads properties, and categories."""

    source_code: str | None = Field(default=None, min_length=1, max_length=64)


class SearchUnifiedProductsArgs(_StrictToolArgs):
    """Search and paginate unified catalog products with bounded date-window metrics."""

    source_code: str = Field(min_length=1, max_length=64)
    date_from: date
    date_to: date
    q: str | None = Field(default=None, min_length=1, max_length=200)
    category: str | None = Field(default=None, min_length=1, max_length=128)
    external_category_id: str | None = Field(default=None, min_length=1, max_length=64)
    status: Literal["publish", "private", "draft"] | None = None
    stock_status: Literal["instock", "outofstock", "onbackorder"] | None = None
    sort_by: IntelligenceSortField = "gsc_clicks"
    sort_dir: SortDirection = "desc"
    page: int = Field(default=1, ge=1, le=MAX_AI_SEARCH_PAGE)
    page_size: int = Field(default=10, ge=1, le=MAX_AI_SEARCH_PAGE_SIZE)
    gsc_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ga4_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ads_account_code: str | None = Field(default=None, min_length=1, max_length=64)


class GetProductPerformanceArgs(_StrictToolArgs):
    """Inspect a canonical product's catalog snapshot, URLs, and optional channel metrics."""

    canonical_product_id: int = Field(ge=1)
    source_code: str = Field(min_length=1, max_length=64)
    date_from: date | None = None
    date_to: date | None = None
    source_product_id: int | None = Field(default=None, ge=1)
    gsc_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ga4_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ads_account_code: str | None = Field(default=None, min_length=1, max_length=64)
    include_daily_trends: bool = False

    @model_validator(mode="after")
    def _validate_date_pair(self) -> Self:
        if (self.date_from is None) != (self.date_to is None):
            raise ValueError("date_from and date_to must both be provided or both omitted.")
        return self


def _validate_unique_positive_ids(ids: list[int], *, field_name: str) -> list[int]:
    if any(pid < 1 for pid in ids):
        raise ValueError(f"{field_name} must contain only positive integer IDs.")
    if len(set(ids)) != len(ids):
        raise ValueError(f"{field_name} must not contain duplicate product IDs.")
    return ids


def _validate_metric_id_list(metric_ids: list[str] | None) -> list[str] | None:
    if metric_ids is None:
        return None
    if len(metric_ids) == 0:
        raise ValueError("metric_ids must contain at least one metric when specified.")
    for mid in metric_ids:
        if mid not in METRIC_REGISTRY_BY_ID:
            raise ValueError(f"Unsupported metric_id '{mid}'.")
    return list(dict.fromkeys(metric_ids))


class CompareProductsArgs(_StrictToolArgs):
    """Compare 2-5 canonical products within one store across approved metrics."""

    source_code: str = Field(min_length=1, max_length=64)
    canonical_product_ids: list[int] = Field(min_length=2, max_length=MAX_AI_COMPARISON_TARGETS)
    date_from: date
    date_to: date
    metric_ids: list[str] | None = None
    gsc_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ga4_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ads_account_code: str | None = Field(default=None, min_length=1, max_length=64)
    include_previous_period: bool = False
    include_daily_trends: bool = False

    @model_validator(mode="after")
    def _check_ids_and_metrics(self) -> Self:
        _validate_unique_positive_ids(
            self.canonical_product_ids, field_name="canonical_product_ids"
        )
        self.metric_ids = _validate_metric_id_list(self.metric_ids)
        return self


class ComparePeriodsArgs(_StrictToolArgs):
    """Compare current vs equal-length prior period for 1-5 canonical products."""

    source_code: str = Field(min_length=1, max_length=64)
    canonical_product_ids: list[int] = Field(min_length=1, max_length=MAX_AI_COMPARISON_TARGETS)
    date_from: date
    date_to: date
    metric_ids: list[str] | None = None
    gsc_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ga4_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ads_account_code: str | None = Field(default=None, min_length=1, max_length=64)
    include_daily_trends: bool = False

    @model_validator(mode="after")
    def _check_ids_and_metrics(self) -> Self:
        _validate_unique_positive_ids(
            self.canonical_product_ids, field_name="canonical_product_ids"
        )
        self.metric_ids = _validate_metric_id_list(self.metric_ids)
        return self


class CompareCohortArgs(_StrictToolArgs):
    """Benchmark one target canonical product against a store-scoped peer cohort."""

    source_code: str = Field(min_length=1, max_length=64)
    target_canonical_product_id: int = Field(ge=1)
    cohort_type: CohortKind
    date_from: date
    date_to: date
    external_category_id: str | None = Field(default=None, min_length=1, max_length=64)
    category: str | None = Field(default=None, min_length=1, max_length=128)
    cohort_canonical_product_ids: list[int] | None = Field(
        default=None, max_length=MAX_AI_COHORT_EXPLICIT_TARGETS
    )
    status: Literal["publish", "private", "draft"] | None = None
    stock_status: Literal["instock", "outofstock", "onbackorder"] | None = None
    min_price: Decimal | None = Field(default=None, ge=Decimal("0"))
    max_price: Decimal | None = Field(default=None, ge=Decimal("0"))
    exclude_target: bool = True
    metric_ids: list[str] | None = None
    gsc_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ga4_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ads_account_code: str | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def _check_cohort(self) -> Self:
        if (
            self.min_price is not None
            and self.max_price is not None
            and self.min_price > self.max_price
        ):
            raise ValueError("min_price must be <= max_price.")
        if self.cohort_canonical_product_ids is not None:
            _validate_unique_positive_ids(
                self.cohort_canonical_product_ids, field_name="cohort_canonical_product_ids"
            )
        if self.cohort_type == "explicit_products" and not self.cohort_canonical_product_ids:
            raise ValueError(
                "cohort_canonical_product_ids is required when cohort_type='explicit_products'."
            )
        self.metric_ids = _validate_metric_id_list(self.metric_ids)
        return self


class GetChannelOverviewArgs(_StrictToolArgs):
    """Retrieve account/property-level overview for one analytical channel (gsc, ga4, or ads)."""

    channel: AiChannel
    code: str = Field(min_length=1, max_length=64)
    date_from: date
    date_to: date
    include_daily_trends: bool = False


_TOOL_MODELS: dict[AiToolName, tuple[type[_StrictToolArgs], str]] = {
    "get_intelligence_context": (
        GetIntelligenceContextArgs,
        "List authorized stores, compatible GSC/GA4/Google Ads properties, and categories.",
    ),
    "search_unified_products": (
        SearchUnifiedProductsArgs,
        "Search/filter catalog products in one store with bounded window metrics (page_size<=25).",
    ),
    "get_product_performance": (
        GetProductPerformanceArgs,
        "Get commercial snapshot, WPML URLs, and optional GSC/GA4/Ads performance for a product.",
    ),
    "compare_products": (
        CompareProductsArgs,
        "Compare 2-5 products within one store across selected METRIC_REGISTRY metrics.",
    ),
    "compare_periods": (
        ComparePeriodsArgs,
        "Compare current vs equal-length previous calendar period for 1-5 products.",
    ),
    "compare_cohort": (
        CompareCohortArgs,
        "Benchmark a product against same_category, explicit_products, or filtered_catalog cohort.",
    ),
    "get_channel_overview": (
        GetChannelOverviewArgs,
        "Get property/account-level totals, coverage, and quality notes for gsc, ga4, or ads.",
    ),
}


@dataclass(frozen=True, slots=True)
class ToolExecutionSuccess:
    """Successful bounded analytical tool execution output."""

    payload: AiEvidencePayload
    sanitized_args: Mapping[str, object]
    duration_ms: float


@dataclass(frozen=True, slots=True)
class ToolExecutionFailure:
    """Structured non-fatal error returned to orchestration when a tool call is invalid/denied."""

    tool_name: str
    call_id: str
    error_code: AiToolErrorCode
    error_message: str
    sanitized_args: Mapping[str, object]
    serialized_json: str
    duration_ms: float


ToolExecutionOutcome = ToolExecutionSuccess | ToolExecutionFailure


def _redact_trace_value(val: object) -> object:
    if isinstance(val, str):
        return redact_sensitive_text(val)
    if isinstance(val, list):
        return [_redact_trace_value(v) for v in cast(list[object], val)]
    if isinstance(val, dict):
        return {str(k): _redact_trace_value(v) for k, v in cast(dict[object, object], val).items()}
    return val


def _sanitize_trace_args(raw_arguments: Mapping[str, object]) -> dict[str, object]:
    return {
        str(k): _redact_trace_value(v) for k, v in raw_arguments.items() if not isinstance(k, bytes)
    }


def _overlap_span_days(
    *,
    req_from: date,
    req_to: date,
    avail_from: date | None,
    avail_to: date | None,
) -> tuple[date | None, date | None, int]:
    if avail_from is None or avail_to is None:
        return None, None, 0
    ov_from = max(req_from, avail_from)
    ov_to = min(req_to, avail_to)
    if ov_from > ov_to:
        return None, None, 0
    return ov_from, ov_to, (ov_to - ov_from).days + 1


class AiToolRegistry:
    """Deterministic, principal-enforcing registry wrapping existing PIP application services."""

    def __init__(
        self,
        *,
        intelligence_service: UnifiedIntelligenceService,
        gsc_service: GscQueryService,
        analytics_service: AnalyticsQueryService,
        ads_service: AdsQueryService,
        normalizer: AiEvidenceNormalizer | None = None,
        window_policy: AnalyticalWindowPolicy | None = None,
    ) -> None:
        self._intelligence = intelligence_service
        self._gsc = gsc_service
        self._analytics = analytics_service
        self._ads = ads_service
        self._normalizer = normalizer or AiEvidenceNormalizer()
        self._window_policy = window_policy or AnalyticalWindowPolicy()

    def tool_definitions(self) -> tuple[AiToolDefinition, ...]:
        """Return flattened JSON schemas for the 7 approved analytical tools."""
        defs: list[AiToolDefinition] = []
        for tool_name in ALLOWED_AI_TOOLS:
            model_cls, description = _TOOL_MODELS[tool_name]
            raw_schema = model_cls.model_json_schema()
            # Keep schema compact and flat for 4B-8B local tool callers.
            raw_schema.pop("title", None)
            defs.append(
                AiToolDefinition(
                    name=tool_name,
                    description=description,
                    parameters_json_schema=raw_schema,
                )
            )
        return tuple(defs)

    async def execute_tool(
        self,
        *,
        call_id: str,
        tool_name: str,
        raw_arguments: Mapping[str, object],
        principal: PrincipalContext,
        trusted_source_code: str | None = None,
    ) -> ToolExecutionOutcome:
        """Validate arguments, enforce principal scope & window limits, and normalize evidence."""
        started = monotonic()
        sanitized_args = _sanitize_trace_args(raw_arguments)
        if tool_name not in _TOOL_MODELS:
            return self._failure(
                call_id=call_id,
                tool_name=tool_name,
                error_code="validation_error",
                message=(
                    f"Tool '{tool_name}' is not permitted; only the 7 read-only "
                    "analytical tools exist."
                ),
                sanitized_args=sanitized_args,
                started=started,
            )

        model_cls, _ = _TOOL_MODELS[tool_name]

        try:
            parsed = model_cls.model_validate(raw_arguments)
        except ValidationError as exc:
            first_msg = exc.errors()[0]["msg"] if exc.errors() else "Invalid tool arguments."
            return self._failure(
                call_id=call_id,
                tool_name=tool_name,
                error_code="validation_error",
                message=f"Invalid arguments for '{tool_name}': {first_msg}",
                sanitized_args=sanitized_args,
                started=started,
            )

        clean_args = _sanitize_trace_args(parsed.model_dump(mode="json"))

        # Enforce caller's trusted context store boundary when explicitly pinned
        arg_source = getattr(parsed, "source_code", None)
        if (
            trusted_source_code is not None
            and isinstance(arg_source, str)
            and arg_source != trusted_source_code
        ):
            return self._failure(
                call_id=call_id,
                tool_name=tool_name,
                error_code="incompatible_scope",
                message=(
                    f"Requested source_code '{arg_source}' conflicts with pinned caller context "
                    f"'{trusted_source_code}'."
                ),
                sanitized_args=clean_args,
                started=started,
            )

        try:
            payload = await self._dispatch(
                tool_name=tool_name,
                parsed=parsed,
                call_id=call_id,
                principal=principal,
            )
            return ToolExecutionSuccess(
                payload=payload,
                sanitized_args=clean_args,
                duration_ms=round((monotonic() - started) * 1000.0, 2),
            )
        except asyncio.CancelledError:
            raise
        except AnalyticalAuthorizationError as exc:
            return self._failure(
                call_id=call_id,
                tool_name=tool_name,
                error_code="authorization_forbidden",
                message=str(exc),
                sanitized_args=clean_args,
                started=started,
            )
        except AnalyticalTimeoutError as exc:
            return self._failure(
                call_id=call_id,
                tool_name=tool_name,
                error_code="execution_timeout",
                message=str(exc),
                sanitized_args=clean_args,
                started=started,
            )
        except (GscNotFoundError, AnalyticsNotFoundError, AdsNotFoundError) as exc:
            return self._failure(
                call_id=call_id,
                tool_name=tool_name,
                error_code="not_found",
                message=str(exc),
                sanitized_args=clean_args,
                started=started,
            )
        except (
            GscValidationError,
            AnalyticsValidationError,
            AdsValidationError,
            ValueError,
        ) as exc:
            msg = str(exc)
            code: AiToolErrorCode = (
                "incompatible_scope"
                if ("not compatible" in msg.lower() or "currency" in msg.lower())
                else "validation_error"
            )
            return self._failure(
                call_id=call_id,
                tool_name=tool_name,
                error_code=code,
                message=msg,
                sanitized_args=clean_args,
                started=started,
            )
        except Exception as exc:
            return self._failure(
                call_id=call_id,
                tool_name=tool_name,
                error_code="execution_error",
                message=f"Tool '{tool_name}' failed ({type(exc).__name__}).",
                sanitized_args=clean_args,
                started=started,
            )

    async def _dispatch(
        self,
        *,
        tool_name: AiToolName,
        parsed: _StrictToolArgs,
        call_id: str,
        principal: PrincipalContext,
    ) -> AiEvidencePayload:
        if tool_name == "get_intelligence_context":
            ctx_args = cast(GetIntelligenceContextArgs, parsed)
            res = await self._intelligence.get_context(
                source_code=ctx_args.source_code,
                principal=principal,
            )
            return self._normalizer.normalize(tool_name=tool_name, call_id=call_id, raw_result=res)

        if tool_name == "search_unified_products":
            s_args = cast(SearchUnifiedProductsArgs, parsed)
            validate_inclusive_date_window(
                date_from=s_args.date_from,
                date_to=s_args.date_to,
                max_days=self._window_policy.max_overview_days,
                scope_label="AI product search",
                error_cls=GscValidationError,
            )
            page = await self._intelligence.list_products(
                source_code=s_args.source_code,
                gsc_property_code=s_args.gsc_property_code,
                ga4_property_code=s_args.ga4_property_code,
                ads_account_code=s_args.ads_account_code,
                date_from=s_args.date_from,
                date_to=s_args.date_to,
                q=s_args.q,
                category=s_args.category,
                external_category_id=s_args.external_category_id,
                status=s_args.status,
                stock_status=s_args.stock_status,
                sort_by=s_args.sort_by,
                sort_dir=s_args.sort_dir,
                page=s_args.page,
                page_size=s_args.page_size,
                principal=principal,
            )
            return self._normalizer.normalize(
                tool_name=tool_name,
                call_id=call_id,
                raw_result=page,
                date_from=s_args.date_from,
                date_to=s_args.date_to,
            )

        if tool_name == "get_product_performance":
            p_args = cast(GetProductPerformanceArgs, parsed)
            detail = await self._intelligence.get_product_detail(
                canonical_product_id=p_args.canonical_product_id,
                source_code=p_args.source_code,
                principal=principal,
            )
            perf = None
            if p_args.date_from is not None and p_args.date_to is not None:
                validate_inclusive_date_window(
                    date_from=p_args.date_from,
                    date_to=p_args.date_to,
                    max_days=self._window_policy.max_comparison_days,
                    scope_label="AI product performance",
                    error_cls=GscValidationError,
                )
                perf = await self._intelligence.get_product_performance(
                    canonical_product_id=p_args.canonical_product_id,
                    source_code=p_args.source_code,
                    source_product_id=p_args.source_product_id,
                    gsc_property_code=p_args.gsc_property_code,
                    ga4_property_code=p_args.ga4_property_code,
                    ads_account_code=p_args.ads_account_code,
                    date_from=p_args.date_from,
                    date_to=p_args.date_to,
                    principal=principal,
                )
            bundle = ProductPerformanceBundle(
                detail=detail,
                performance=perf,
                include_daily_trends=p_args.include_daily_trends,
                requested_from=p_args.date_from,
                requested_to=p_args.date_to,
            )
            return self._normalizer.normalize(
                tool_name=tool_name, call_id=call_id, raw_result=bundle
            )

        if tool_name == "compare_products":
            cp_args = cast(CompareProductsArgs, parsed)
            validate_inclusive_date_window(
                date_from=cp_args.date_from,
                date_to=cp_args.date_to,
                max_days=self._window_policy.max_comparison_days,
                scope_label="AI product comparison",
                error_cls=GscValidationError,
            )
            targets = tuple(
                ComparisonProductTarget(canonical_product_id=pid)
                for pid in cp_args.canonical_product_ids
            )
            res = await self._intelligence.compare_products(
                source_code=cp_args.source_code,
                targets=targets,
                gsc_property_code=cp_args.gsc_property_code,
                ga4_property_code=cp_args.ga4_property_code,
                ads_account_code=cp_args.ads_account_code,
                date_from=cp_args.date_from,
                date_to=cp_args.date_to,
                metric_ids=tuple(cp_args.metric_ids) if cp_args.metric_ids else None,
                include_previous_period=cp_args.include_previous_period,
                principal=principal,
            )
            return self._normalizer.normalize(tool_name=tool_name, call_id=call_id, raw_result=res)

        if tool_name == "compare_periods":
            per_args = cast(ComparePeriodsArgs, parsed)
            validate_inclusive_date_window(
                date_from=per_args.date_from,
                date_to=per_args.date_to,
                max_days=self._window_policy.max_comparison_days,
                scope_label="AI period comparison",
                error_cls=GscValidationError,
            )
            targets = tuple(
                ComparisonProductTarget(canonical_product_id=pid)
                for pid in per_args.canonical_product_ids
            )
            res = await self._intelligence.compare_periods(
                source_code=per_args.source_code,
                targets=targets,
                gsc_property_code=per_args.gsc_property_code,
                ga4_property_code=per_args.ga4_property_code,
                ads_account_code=per_args.ads_account_code,
                date_from=per_args.date_from,
                date_to=per_args.date_to,
                metric_ids=tuple(per_args.metric_ids) if per_args.metric_ids else None,
                principal=principal,
            )
            return self._normalizer.normalize(tool_name=tool_name, call_id=call_id, raw_result=res)

        if tool_name == "compare_cohort":
            coh_args = cast(CompareCohortArgs, parsed)
            validate_inclusive_date_window(
                date_from=coh_args.date_from,
                date_to=coh_args.date_to,
                max_days=self._window_policy.max_cohort_days,
                scope_label="AI cohort comparison",
                error_cls=GscValidationError,
            )
            cohort_targets = tuple(
                ComparisonProductTarget(canonical_product_id=pid)
                for pid in (coh_args.cohort_canonical_product_ids or ())
            )
            filters = CohortFilterCriteria(
                category_name=coh_args.category,
                external_category_id=coh_args.external_category_id,
                status=coh_args.status,
                stock_status=coh_args.stock_status,
                min_price=coh_args.min_price,
                max_price=coh_args.max_price,
            )
            res = await self._intelligence.compare_cohort(
                source_code=coh_args.source_code,
                target=ComparisonProductTarget(
                    canonical_product_id=coh_args.target_canonical_product_id
                ),
                cohort_type=coh_args.cohort_type,
                cohort_targets=cohort_targets,
                filters=filters,
                exclude_target=coh_args.exclude_target,
                gsc_property_code=coh_args.gsc_property_code,
                ga4_property_code=coh_args.ga4_property_code,
                ads_account_code=coh_args.ads_account_code,
                date_from=coh_args.date_from,
                date_to=coh_args.date_to,
                metric_ids=tuple(coh_args.metric_ids) if coh_args.metric_ids else None,
                principal=principal,
            )
            return self._normalizer.normalize(tool_name=tool_name, call_id=call_id, raw_result=res)

        ch_args = cast(GetChannelOverviewArgs, parsed)
        bundle = await self._load_channel_overview(ch_args=ch_args, principal=principal)
        return self._normalizer.normalize(tool_name=tool_name, call_id=call_id, raw_result=bundle)

    async def _load_channel_overview(
        self,
        *,
        ch_args: GetChannelOverviewArgs,
        principal: PrincipalContext,
    ) -> ChannelOverviewBundle:
        validate_inclusive_date_window(
            date_from=ch_args.date_from,
            date_to=ch_args.date_to,
            max_days=self._window_policy.max_overview_days,
            scope_label=f"AI {ch_args.channel.upper()} overview",
            error_cls=GscValidationError,
        )
        if ch_args.channel == "gsc":
            principal.require_gsc_property(ch_args.code)
            summary = await self._gsc.get_summary(
                property_code=ch_args.code,
                date_from=ch_args.date_from,
                date_to=ch_args.date_to,
                principal=principal,
            )
            props = await self._gsc.list_properties(principal=principal)
            prop_view = next((p for p in props if p.property_code == ch_args.code), None)
            runs = await self._gsc.list_import_runs(
                property_code=ch_args.code, limit=50, principal=principal
            )
            succeeded = [r for r in runs if r.status == "succeeded"]
            avail_min = min((r.date_start for r in succeeded), default=None)
            avail_max = max(
                (r.date_end for r in succeeded), default=summary.quality.latest_data_date
            )
            if avail_min is None and summary.daily_trend:
                avail_min = min(pt.report_date for pt in summary.daily_trend)
            if avail_max is None and summary.daily_trend:
                avail_max = max(pt.report_date for pt in summary.daily_trend)
            cov_from, cov_to, cov_days = _overlap_span_days(
                req_from=ch_args.date_from,
                req_to=ch_args.date_to,
                avail_from=avail_min,
                avail_to=avail_max,
            )
            return ChannelOverviewBundle(
                channel="gsc",
                code=ch_args.code,
                date_from=ch_args.date_from,
                date_to=ch_args.date_to,
                include_daily_trends=ch_args.include_daily_trends,
                time_zone="America/Los_Angeles (Pacific Time)",
                eligible_source_codes=(
                    prop_view.eligible_source_codes if prop_view is not None else ()
                ),
                covered_from=cov_from,
                covered_to=cov_to,
                covered_days=cov_days,
                last_import_at=summary.quality.last_import_at,
                latest_data_date=summary.quality.latest_data_date,
                gsc_summary=summary,
            )

        if ch_args.channel == "ga4":
            principal.require_ga4_property(ch_args.code)
            summary = await self._analytics.get_summary(
                property_code=ch_args.code,
                date_from=ch_args.date_from,
                date_to=ch_args.date_to,
                principal=principal,
            )
            props = await self._analytics.list_properties(principal=principal)
            prop_view = next((p for p in props if p.property_code == ch_args.code), None)
            imports = await self._analytics.list_imports(
                property_code=ch_args.code, page=1, page_size=50, principal=principal
            )
            succeeded = [r for r in imports.items if r.status == "succeeded"]
            avail_min = min((r.date_start for r in succeeded), default=None)
            avail_max = max((r.date_end for r in succeeded), default=None)
            last_import = max(
                (r.finished_at or r.started_at for r in succeeded),
                default=None,
            )
            _, daily = await self._analytics.list_daily(
                property_code=ch_args.code,
                date_from=ch_args.date_from,
                date_to=ch_args.date_to,
                principal=principal,
            )
            if avail_min is None and daily:
                avail_min = min(pt.report_date for pt in daily)
            if avail_max is None and daily:
                avail_max = max(pt.report_date for pt in daily)
            cov_from, cov_to, cov_days = _overlap_span_days(
                req_from=ch_args.date_from,
                req_to=ch_args.date_to,
                avail_from=avail_min,
                avail_to=avail_max,
            )
            purchase_obs = summary.reported_totals.items_purchased > 0 or (
                not summary.quality_warnings.zero_purchases_in_window
            )
            return ChannelOverviewBundle(
                channel="ga4",
                code=ch_args.code,
                date_from=ch_args.date_from,
                date_to=ch_args.date_to,
                include_daily_trends=ch_args.include_daily_trends,
                time_zone=summary.time_zone,
                eligible_source_codes=(
                    prop_view.eligible_source_codes if prop_view is not None else ()
                ),
                covered_from=cov_from,
                covered_to=cov_to,
                covered_days=cov_days,
                last_import_at=last_import,
                latest_data_date=avail_max,
                ga4_summary=summary,
                purchase_tracking_observed=purchase_obs,
                ga4_daily_dates=tuple(
                    (
                        pt.report_date,
                        pt.reported.items_viewed,
                        pt.reported.items_added_to_cart,
                        pt.reported.items_purchased,
                        pt.reported.item_revenue,
                    )
                    for pt in daily
                ),
            )

        principal.require_ads_account(ch_args.code)
        summary = await self._ads.get_summary(
            account_code=ch_args.code,
            date_from=ch_args.date_from,
            date_to=ch_args.date_to,
            principal=principal,
        )
        accounts = await self._ads.list_accounts(principal=principal)
        acc_view = next((a for a in accounts if a.account_code == ch_args.code), None)
        runs = await self._ads.list_import_runs(
            account_code=ch_args.code, limit=50, principal=principal
        )
        succeeded = [r for r in runs if r.status == "succeeded"]
        last_import = max((r.finished_at or r.started_at for r in succeeded), default=None)
        avail_min_candidates = [
            d
            for d in (summary.available_campaign_date_min, summary.available_product_date_min)
            if d is not None
        ]
        avail_max_candidates = [
            d
            for d in (summary.available_campaign_date_max, summary.available_product_date_max)
            if d is not None
        ]
        avail_min = min(avail_min_candidates, default=None)
        avail_max = max(avail_max_candidates, default=None)
        cov_from, cov_to, cov_days = _overlap_span_days(
            req_from=ch_args.date_from,
            req_to=ch_args.date_to,
            avail_from=avail_min,
            avail_to=avail_max,
        )
        return ChannelOverviewBundle(
            channel="ads",
            code=ch_args.code,
            date_from=ch_args.date_from,
            date_to=ch_args.date_to,
            include_daily_trends=ch_args.include_daily_trends,
            time_zone=acc_view.time_zone if acc_view is not None else "Europe/Madrid",
            eligible_source_codes=(acc_view.eligible_source_codes if acc_view is not None else ()),
            covered_from=cov_from,
            covered_to=cov_to,
            covered_days=cov_days,
            last_import_at=last_import,
            latest_data_date=avail_max,
            ads_summary=summary,
        )

    @staticmethod
    def _failure(
        *,
        call_id: str,
        tool_name: str,
        error_code: AiToolErrorCode,
        message: str,
        sanitized_args: Mapping[str, object],
        started: float,
    ) -> ToolExecutionFailure:
        import json

        cleaned_msg = redact_sensitive_text(message)
        serialized = json.dumps(
            {
                "tool_name": tool_name,
                "call_id": call_id,
                "error": True,
                "error_code": error_code,
                "message": cleaned_msg,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return ToolExecutionFailure(
            tool_name=tool_name,
            call_id=call_id,
            error_code=error_code,
            error_message=cleaned_msg,
            sanitized_args=sanitized_args,
            serialized_json=serialized,
            duration_ms=round((monotonic() - started) * 1000.0, 2),
        )
