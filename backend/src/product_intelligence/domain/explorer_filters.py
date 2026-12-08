"""Pure domain assortment scopes and composable metric filters for Products Explorer."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal

from product_intelligence.domain.comparison import METRIC_REGISTRY_BY_ID
from product_intelligence.domain.gsc import GscValidationError

AssortmentScope = Literal["all_catalogue", "in_stock_now", "observed_in_period"]
ExplorerFilterOperator = Literal["gte", "lte", "has_value", "no_value"]

VALID_ASSORTMENT_SCOPES: frozenset[str] = frozenset(
    {"all_catalogue", "in_stock_now", "observed_in_period"}
)
VALID_FILTER_OPERATORS: frozenset[str] = frozenset({"gte", "lte", "has_value", "no_value"})

# Strictly the 18 numeric metrics in METRIC_REGISTRY (excluding enum woo_stock_status).
# ads_cpa is intentionally not included because it is not in METRIC_REGISTRY and is not
# computed as a canonical product metric.
FILTERABLE_EXPLORER_METRICS: frozenset[str] = frozenset(
    metric_id for metric_id, entry in METRIC_REGISTRY_BY_ID.items() if entry.unit != "enum"
)

RATIO_UNIT_BOUNDED_METRICS: frozenset[str] = frozenset({"gsc_ctr", "ads_ctr"})
MAX_EXPLORER_FILTER_CONDITIONS = 24


@dataclass(frozen=True, slots=True)
class ExplorerMetricFilter:
    """Typed single filter condition evaluated against canonical product metrics."""

    metric_id: str
    operator: ExplorerFilterOperator
    value: Decimal | None = None


def parse_explorer_metric_filter(raw: str) -> ExplorerMetricFilter:
    """Parse one `metric_id:op[:value]` query token into a typed ExplorerMetricFilter."""
    token = raw.strip()
    if not token:
        raise GscValidationError("metric_filter condition must not be empty.")
    parts = token.split(":")
    if len(parts) not in {2, 3}:
        raise GscValidationError(
            f"Invalid metric_filter '{raw}'. Expected '<metric_id>:<gte|lte>:<number>' "
            "or '<metric_id>:<has_value|no_value>'."
        )
    metric_id = parts[0].strip()
    operator = parts[1].strip()
    if metric_id not in FILTERABLE_EXPLORER_METRICS:
        raise GscValidationError(
            f"Unsupported filter metric '{metric_id}'. Supported metrics: "
            f"{', '.join(sorted(FILTERABLE_EXPLORER_METRICS))}."
        )
    if operator not in VALID_FILTER_OPERATORS:
        raise GscValidationError(
            f"Unsupported filter operator '{operator}' for metric '{metric_id}'. "
            "Supported operators: gte, lte, has_value, no_value."
        )

    typed_op: ExplorerFilterOperator = operator  # type: ignore[assignment]
    if typed_op in {"has_value", "no_value"}:
        if len(parts) == 3 and parts[2].strip() != "":
            raise GscValidationError(
                f"Operator '{typed_op}' for metric '{metric_id}' does not accept a numeric value."
            )
        return ExplorerMetricFilter(metric_id=metric_id, operator=typed_op, value=None)

    if len(parts) != 3 or not parts[2].strip():
        raise GscValidationError(
            f"Operator '{typed_op}' for metric '{metric_id}' requires a numeric bound."
        )
    raw_val = parts[2].strip()
    try:
        dec_val = Decimal(raw_val)
    except InvalidOperation as exc:
        raise GscValidationError(
            f"Invalid numeric bound '{raw_val}' for metric '{metric_id}'."
        ) from exc
    if not dec_val.is_finite():
        raise GscValidationError(
            f"Numeric bound '{raw_val}' for metric '{metric_id}' must be finite."
        )
    return ExplorerMetricFilter(metric_id=metric_id, operator=typed_op, value=dec_val)


def validate_explorer_metric_filters(
    filters: Sequence[ExplorerMetricFilter],
) -> tuple[ExplorerMetricFilter, ...]:
    """Validate metric IDs, operators, bounds, units, and contradictory combinations."""
    if len(filters) > MAX_EXPLORER_FILTER_CONDITIONS:
        raise GscValidationError(
            f"At most {MAX_EXPLORER_FILTER_CONDITIONS} metric_filter conditions are allowed."
        )

    min_by_metric: dict[str, Decimal] = {}
    max_by_metric: dict[str, Decimal] = {}
    obs_state_by_metric: dict[str, set[str]] = {}
    has_bound_metrics: set[str] = set()

    validated: list[ExplorerMetricFilter] = []
    for cond in filters:
        if cond.metric_id not in FILTERABLE_EXPLORER_METRICS:
            raise GscValidationError(f"Unsupported filter metric '{cond.metric_id}'.")
        if cond.operator not in VALID_FILTER_OPERATORS:
            raise GscValidationError(
                f"Unsupported filter operator '{cond.operator}' for metric '{cond.metric_id}'."
            )

        if cond.operator in {"has_value", "no_value"}:
            if cond.value is not None:
                raise GscValidationError(
                    f"Operator '{cond.operator}' for metric '{cond.metric_id}' "
                    "must not specify a numeric value."
                )
            obs_state_by_metric.setdefault(cond.metric_id, set()).add(cond.operator)
        else:
            if cond.value is None or not cond.value.is_finite():
                raise GscValidationError(
                    f"Operator '{cond.operator}' for metric '{cond.metric_id}' "
                    "requires a finite numeric bound."
                )
            if cond.value < Decimal("0"):
                raise GscValidationError(
                    f"Numeric bound for metric '{cond.metric_id}' cannot be negative."
                )
            if cond.metric_id in RATIO_UNIT_BOUNDED_METRICS and cond.value > Decimal("1"):
                raise GscValidationError(
                    f"Ratio metric '{cond.metric_id}' must be specified between 0 and 1 "
                    "(e.g. 0.05 for 5%)."
                )
            has_bound_metrics.add(cond.metric_id)
            if cond.operator == "gte":
                prev_min = min_by_metric.get(cond.metric_id)
                if prev_min is None or cond.value > prev_min:
                    min_by_metric[cond.metric_id] = cond.value
            else:
                prev_max = max_by_metric.get(cond.metric_id)
                if prev_max is None or cond.value < prev_max:
                    max_by_metric[cond.metric_id] = cond.value
        validated.append(cond)

    for metric_id, states in obs_state_by_metric.items():
        if "has_value" in states and "no_value" in states:
            raise GscValidationError(
                f"Contradictory filter conditions for '{metric_id}': "
                "cannot require both 'has_value' and 'no_value'."
            )
        if "no_value" in states and metric_id in has_bound_metrics:
            raise GscValidationError(
                f"Contradictory filter conditions for '{metric_id}': "
                "cannot combine 'no_value' with a numeric bound."
            )

    for metric_id, lower in min_by_metric.items():
        upper = max_by_metric.get(metric_id)
        if upper is not None and lower > upper:
            raise GscValidationError(
                f"Contradictory range for '{metric_id}': "
                f"minimum ({lower}) exceeds maximum ({upper})."
            )

    return tuple(validated)


def parse_and_validate_explorer_filters(
    raw_filters: Sequence[str] | Sequence[ExplorerMetricFilter] | None,
) -> tuple[ExplorerMetricFilter, ...]:
    """Accept raw query tokens or typed filters and return validated ExplorerMetricFilter tuple."""
    if not raw_filters:
        return ()
    parsed: list[ExplorerMetricFilter] = []
    for item in raw_filters:
        if isinstance(item, ExplorerMetricFilter):
            parsed.append(item)
        else:
            parsed.append(parse_explorer_metric_filter(item))
    return validate_explorer_metric_filters(parsed)


def matches_assortment_scope(
    *,
    assortment_scope: AssortmentScope,
    stock_status: str,
    has_gsc_observation: bool,
    has_ga4_observation: bool,
    has_ads_observation: bool,
) -> bool:
    """Evaluate independent product assortment scope against current stock or period observations.

    - `all_catalogue`: includes all catalogue products (including out-of-stock).
    - `in_stock_now`: requires current source-reported stock status `instock` (never assumes
      `stock_quantity > 0` alone means available for sale).
    - `observed_in_period`: requires at least one matched (non-ambiguous) observation in the
      selected reporting window across authorized/configured analytical sources (preserving
      historical out-of-stock products with observations; distinguishes observed rows from
      absence of observations).
    """
    if assortment_scope == "all_catalogue":
        return True
    if assortment_scope == "in_stock_now":
        return stock_status.strip().lower() == "instock"
    return has_gsc_observation or has_ga4_observation or has_ads_observation


def _to_comparable_decimal(value: Decimal | int | float) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    return Decimal(str(value))


def matches_explorer_filters(
    *,
    metric_values: Mapping[str, Decimal | int | float | None],
    filters: Sequence[ExplorerMetricFilter],
) -> bool:
    """Evaluate all filter conditions with AND semantics and strict metric-availability rules.

    - Null/unavailable metrics (`None` — whether due to missing observations, undefined ratios,
      unconfigured sources, or withheld values) NEVER match `gte` or `lte`.
    - `has_value` matches any non-null numerical value, including zero (`0`).
    - `no_value` matches strictly `None` (metric availability predicate, not a source
      observation classification).
    """
    for cond in filters:
        raw_val = metric_values.get(cond.metric_id)
        if cond.operator == "has_value":
            if raw_val is None:
                return False
            continue
        if cond.operator == "no_value":
            if raw_val is not None:
                return False
            continue
        if raw_val is None or cond.value is None:
            return False
        dec_val = _to_comparable_decimal(raw_val)
        if cond.operator == "gte" and dec_val < cond.value:
            return False
        if cond.operator == "lte" and dec_val > cond.value:
            return False
    return True
