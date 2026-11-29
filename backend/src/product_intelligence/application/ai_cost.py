"""Configurable inference cost estimation for empirical local vs. remote comparisons.

Pricing rates live strictly in application config/data tables rather than analytical domain math
and keep currency and verification dates explicit.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal, cast

from product_intelligence.domain.ai_analyst import AiProviderKind, AiTokenBudgetUsage

CostStatus = Literal["actual", "estimated", "zero_local", "unavailable"]

DEFAULT_PRICING_CURRENCY: str = "USD"
DEFAULT_PRICING_DATE: str = "2026-11-26"
_ONE_MILLION: Decimal = Decimal("1000000")
_USD_QUANTUM: Decimal = Decimal("0.000001")


@dataclass(frozen=True, slots=True)
class ModelPricingRate:
    """Explicit per-1M-token API pricing schedule for one model."""

    model_id: str
    provider_kind: AiProviderKind
    input_per_million_usd: Decimal
    cached_input_per_million_usd: Decimal
    output_per_million_usd: Decimal
    currency: str = DEFAULT_PRICING_CURRENCY
    pricing_date: str = DEFAULT_PRICING_DATE
    source_note: str = ""


DEFAULT_VERIFIED_PRICING_TABLE: dict[str, ModelPricingRate] = {
    "gpt-5-mini": ModelPricingRate(
        model_id="gpt-5-mini",
        provider_kind="remote_api",
        input_per_million_usd=Decimal("0.25"),
        cached_input_per_million_usd=Decimal("0.125"),
        output_per_million_usd=Decimal("2.00"),
        source_note="OpenAI API pricing (gpt-5-mini)",
    ),
    "gpt-5-nano": ModelPricingRate(
        model_id="gpt-5-nano",
        provider_kind="remote_api",
        input_per_million_usd=Decimal("0.05"),
        cached_input_per_million_usd=Decimal("0.025"),
        output_per_million_usd=Decimal("0.40"),
        source_note="OpenAI API pricing (gpt-5-nano)",
    ),
    "gpt-4.1-mini": ModelPricingRate(
        model_id="gpt-4.1-mini",
        provider_kind="remote_api",
        input_per_million_usd=Decimal("0.40"),
        cached_input_per_million_usd=Decimal("0.10"),
        output_per_million_usd=Decimal("1.60"),
        source_note="OpenAI API pricing (gpt-4.1-mini)",
    ),
    "gpt-4.1-nano": ModelPricingRate(
        model_id="gpt-4.1-nano",
        provider_kind="remote_api",
        input_per_million_usd=Decimal("0.10"),
        cached_input_per_million_usd=Decimal("0.025"),
        output_per_million_usd=Decimal("0.40"),
        source_note="OpenAI API pricing (gpt-4.1-nano)",
    ),
    "gpt-5": ModelPricingRate(
        model_id="gpt-5",
        provider_kind="remote_api",
        input_per_million_usd=Decimal("1.25"),
        cached_input_per_million_usd=Decimal("0.125"),
        output_per_million_usd=Decimal("10.00"),
        source_note="OpenAI API pricing (gpt-5)",
    ),
    "gpt-4.1": ModelPricingRate(
        model_id="gpt-4.1",
        provider_kind="remote_api",
        input_per_million_usd=Decimal("2.00"),
        cached_input_per_million_usd=Decimal("0.50"),
        output_per_million_usd=Decimal("8.00"),
        source_note="OpenAI API pricing (gpt-4.1)",
    ),
    "qwen3.5-4b": ModelPricingRate(
        model_id="qwen3.5-4b",
        provider_kind="local_llama_cpp",
        input_per_million_usd=Decimal("0"),
        cached_input_per_million_usd=Decimal("0"),
        output_per_million_usd=Decimal("0"),
        source_note="Local self-hosted GGUF inference ($0 marginal API token cost)",
    ),
}


@dataclass(frozen=True, slots=True)
class AiCostEstimate:
    """Deterministic inference cost breakdown distinguishing actual vs. estimated vs. zero local."""

    status: CostStatus
    currency: str
    pricing_date: str | None
    matched_model_id: str | None
    uncached_input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_tokens: int | None
    uncached_input_usd: Decimal | None
    cached_input_usd: Decimal | None
    output_usd: Decimal | None
    total_usd: Decimal | None
    note: str

    def to_dict(self) -> dict[str, object]:
        """Serialize cost breakdown deterministically without float rounding drift."""
        return {
            "status": self.status,
            "currency": self.currency,
            "pricing_date": self.pricing_date,
            "matched_model_id": self.matched_model_id,
            "uncached_input_tokens": self.uncached_input_tokens,
            "cached_input_tokens": self.cached_input_tokens,
            "output_tokens": self.output_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "uncached_input_usd": (
                str(self.uncached_input_usd) if self.uncached_input_usd is not None else None
            ),
            "cached_input_usd": (
                str(self.cached_input_usd) if self.cached_input_usd is not None else None
            ),
            "output_usd": str(self.output_usd) if self.output_usd is not None else None,
            "total_usd": str(self.total_usd) if self.total_usd is not None else None,
            "note": self.note,
        }


def load_pricing_table_from_json(raw_json: str) -> dict[str, ModelPricingRate]:
    """Parse an explicit pricing override JSON object mapping model_id -> rate object."""
    decoded: object = json.loads(raw_json)
    if not isinstance(decoded, dict):
        raise ValueError("Pricing table JSON must decode to a dictionary keyed by model_id.")
    table: dict[str, ModelPricingRate] = {}
    for model_key, raw_entry in cast(dict[object, object], decoded).items():
        if not isinstance(model_key, str) or not isinstance(raw_entry, dict):
            raise ValueError("Each pricing table entry must be a JSON object.")
        entry = cast(dict[str, object], raw_entry)
        provider_raw = str(entry.get("provider_kind", "remote_api"))
        if provider_raw == "local_llama_cpp":
            provider_kind: AiProviderKind = "local_llama_cpp"
        elif provider_raw == "remote_api":
            provider_kind = "remote_api"
        else:
            raise ValueError(f"Unsupported provider_kind in pricing override: {provider_raw!r}")
        table[model_key.strip()] = ModelPricingRate(
            model_id=model_key.strip(),
            provider_kind=provider_kind,
            input_per_million_usd=Decimal(str(entry["input_per_million_usd"])),
            cached_input_per_million_usd=Decimal(
                str(entry.get("cached_input_per_million_usd", entry["input_per_million_usd"]))
            ),
            output_per_million_usd=Decimal(str(entry["output_per_million_usd"])),
            currency=str(entry.get("currency", DEFAULT_PRICING_CURRENCY)),
            pricing_date=str(entry.get("pricing_date", DEFAULT_PRICING_DATE)),
            source_note=str(entry.get("source_note", "Custom pricing override")),
        )
    return table


def resolve_pricing_rate(
    model_id: str | None,
    *,
    provider_kind: AiProviderKind,
    custom_table: Mapping[str, ModelPricingRate] | None = None,
) -> ModelPricingRate | None:
    """Resolve pricing by exact match or snapshot prefix (longest match wins)."""
    if provider_kind == "local_llama_cpp":
        cleaned_local = (model_id or "local_llama_cpp").strip()
        return ModelPricingRate(
            model_id=cleaned_local,
            provider_kind="local_llama_cpp",
            input_per_million_usd=Decimal("0"),
            cached_input_per_million_usd=Decimal("0"),
            output_per_million_usd=Decimal("0"),
            source_note="Local self-hosted inference ($0 marginal API cost)",
        )
    if not model_id or not model_id.strip():
        return None
    table = dict(DEFAULT_VERIFIED_PRICING_TABLE)
    if custom_table:
        table.update(custom_table)
    lowered = model_id.strip().lower()
    if lowered in table:
        return table[lowered]
    # Match snapshot variants such as `gpt-5-mini-2026-08-07` safely via longest prefix + `-`
    for candidate_key in sorted(table.keys(), key=len, reverse=True):
        if lowered.startswith(candidate_key.lower() + "-"):
            return table[candidate_key]
    return None


def _quantize_usd(amount: Decimal) -> Decimal:
    return amount.quantize(_USD_QUANTUM, rounding=ROUND_HALF_UP)


def estimate_inference_cost(
    *,
    model_id: str | None,
    provider_kind: AiProviderKind,
    budget: AiTokenBudgetUsage,
    custom_pricing_table: Mapping[str, ModelPricingRate] | None = None,
) -> AiCostEstimate:
    """Compute cost breakdown treating cached input and reasoning tokens strictly as subsets."""
    rate = resolve_pricing_rate(
        model_id, provider_kind=provider_kind, custom_table=custom_pricing_table
    )
    if provider_kind == "local_llama_cpp":
        prompt_val = (
            budget.provider_prompt_tokens
            if budget.provider_prompt_tokens is not None
            else budget.estimated_prompt_tokens_cumulative
        )
        cached_val = min(budget.provider_cached_prompt_tokens or 0, prompt_val)
        output_val = budget.provider_completion_tokens or 0
        return AiCostEstimate(
            status="zero_local",
            currency=rate.currency if rate else DEFAULT_PRICING_CURRENCY,
            pricing_date=rate.pricing_date if rate else DEFAULT_PRICING_DATE,
            matched_model_id=rate.model_id if rate else model_id,
            uncached_input_tokens=max(0, prompt_val - cached_val),
            cached_input_tokens=cached_val,
            output_tokens=output_val,
            reasoning_tokens=budget.provider_reasoning_tokens,
            uncached_input_usd=Decimal("0.000000"),
            cached_input_usd=Decimal("0.000000"),
            output_usd=Decimal("0.000000"),
            total_usd=Decimal("0.000000"),
            note="Local self-hosted runtime has $0.000000 remote API token charges.",
        )

    if rate is None:
        return AiCostEstimate(
            status="unavailable",
            currency=DEFAULT_PRICING_CURRENCY,
            pricing_date=None,
            matched_model_id=None,
            uncached_input_tokens=budget.provider_prompt_tokens
            or budget.estimated_prompt_tokens_cumulative,
            cached_input_tokens=budget.provider_cached_prompt_tokens or 0,
            output_tokens=budget.provider_completion_tokens or 0,
            reasoning_tokens=budget.provider_reasoning_tokens,
            uncached_input_usd=None,
            cached_input_usd=None,
            output_usd=None,
            total_usd=None,
            note=f"No configured pricing rate for remote model {model_id!r}.",
        )

    has_actual_usage = (
        budget.provider_prompt_tokens is not None and budget.provider_completion_tokens is not None
    )
    if has_actual_usage:
        assert budget.provider_prompt_tokens is not None
        assert budget.provider_completion_tokens is not None
        total_in = budget.provider_prompt_tokens
        cached_in = min(max(0, budget.provider_cached_prompt_tokens or 0), total_in)
        uncached_in = total_in - cached_in
        out_tokens = budget.provider_completion_tokens
        status: CostStatus = "actual"
        note = (
            "Computed from provider-reported usage (cached input deducted as subset of input; "
            "reasoning tokens reported transparently inside output_tokens)."
        )
    elif budget.estimated_prompt_tokens_cumulative > 0 or (
        budget.provider_completion_tokens is not None
    ):
        uncached_in = budget.estimated_prompt_tokens_cumulative
        cached_in = 0
        out_tokens = budget.provider_completion_tokens or 0
        status = "estimated"
        note = "Estimated from character/4 prompt tokens because provider omitted full token usage."
    else:
        return AiCostEstimate(
            status="unavailable",
            currency=rate.currency,
            pricing_date=rate.pricing_date,
            matched_model_id=rate.model_id,
            uncached_input_tokens=0,
            cached_input_tokens=0,
            output_tokens=0,
            reasoning_tokens=budget.provider_reasoning_tokens,
            uncached_input_usd=None,
            cached_input_usd=None,
            output_usd=None,
            total_usd=None,
            note="Token counts unavailable for remote inference cost estimation.",
        )

    in_cost = _quantize_usd((Decimal(uncached_in) / _ONE_MILLION) * rate.input_per_million_usd)
    cached_cost = _quantize_usd(
        (Decimal(cached_in) / _ONE_MILLION) * rate.cached_input_per_million_usd
    )
    out_cost = _quantize_usd((Decimal(out_tokens) / _ONE_MILLION) * rate.output_per_million_usd)
    return AiCostEstimate(
        status=status,
        currency=rate.currency,
        pricing_date=rate.pricing_date,
        matched_model_id=rate.model_id,
        uncached_input_tokens=uncached_in,
        cached_input_tokens=cached_in,
        output_tokens=out_tokens,
        reasoning_tokens=budget.provider_reasoning_tokens,
        uncached_input_usd=in_cost,
        cached_input_usd=cached_cost,
        output_usd=out_cost,
        total_usd=in_cost + cached_cost + out_cost,
        note=note,
    )
