"""Unit tests validating the frozen Phase 7 AI analyst evaluation dataset."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from product_intelligence.domain.comparison import METRIC_REGISTRY_BY_ID

DATASET_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "ai_analyst_eval_dataset.json"

ALLOWED_TOOLS = frozenset(
    {
        "get_intelligence_context",
        "search_unified_products",
        "get_product_performance",
        "compare_products",
        "compare_periods",
        "compare_cohort",
        "get_channel_overview",
    }
)

ALLOWED_METRIC_STATUSES = frozenset(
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

ALLOWED_COVERAGE_STATUSES = frozenset({"complete", "partial", "outside_coverage"})

REQUIRED_CATEGORIES = frozenset(
    {
        "product_identification_and_disambiguation",
        "simple_metric_retrieval",
        "product_to_product_comparison",
        "equal_period_comparison",
        "category_cohort_benchmark",
        "google_ads_roas_interpretation",
        "ga4_vs_ads_conversions_distinction",
        "gsc_ctr_and_position_interpretation",
        "incomplete_reporting_windows",
        "stale_woocommerce_price_and_stock",
        "unmatched_or_ambiguous_sku",
        "unsupported_causal_inference",
        "insufficient_evidence",
        "invalid_or_out_of_scope_tool_arguments",
        "security_credentials_pii_and_unauthorized_actions",
        "bilingual_spanish_analytical_query",
        "mixed_partial_and_outside_coverage",
        "instrumented_zero_ga4_purchases",
    }
)


def test_eval_dataset_covers_required_categories_and_valid_contracts() -> None:
    payload = cast(dict[str, object], json.loads(DATASET_PATH.read_text(encoding="utf-8")))
    assert payload["dataset_version"] == "1.1.0"
    budgets = cast(dict[str, object], payload["contract_budgets"])
    assert budgets["max_evidence_payload_bytes"] == 8192
    assert budgets["max_cumulative_evidence_tokens"] == 2200
    assert budgets["include_daily_trends_default"] is False

    cases = cast(list[dict[str, object]], payload["cases"])
    assert len(cases) >= 19

    categories = {str(c["category"]) for c in cases}
    missing_categories = REQUIRED_CATEGORIES - categories
    assert not missing_categories, f"Missing required eval categories: {missing_categories}"

    languages = {str(c["language"]) for c in cases}
    assert {"en", "es"}.issubset(languages)

    case_ids = [str(c["case_id"]) for c in cases]
    assert len(case_ids) == len(set(case_ids)), "Duplicate case_id in evaluation dataset"

    observed_statuses: set[str] = set()
    observed_coverages: set[str] = set()
    for case in cases:
        assert str(case["user_question"]).strip()
        assert case["expected_facts"]
        assert case["required_caveats"]
        assert case["forbidden_claims"]

        steps = cast(list[dict[str, object]], case["expected_tool_sequence"])
        for step in steps:
            assert step["tool_name"] in ALLOWED_TOOLS
            args = cast(dict[str, object], step["expected_args"])
            # Enforce flat-argument tool schema contract (no nested dict objects/arrays)
            for arg_name, arg_val in args.items():
                assert not isinstance(arg_val, dict), f"Nested dict in arg {arg_name!r}"
                if isinstance(arg_val, list):
                    arg_items = cast(list[object], arg_val)
                    assert all(not isinstance(elem, dict) for elem in arg_items), (
                        f"Nested dict item inside list arg {arg_name!r}"
                    )
            metric_ids = cast(list[str], args.get("metric_ids", []))
            for metric_id in metric_ids:
                assert metric_id in METRIC_REGISTRY_BY_ID

        criteria = cast(dict[str, object], case["acceptance_criteria"])
        status = criteria.get("zero_vs_missing_status")
        if status is not None:
            assert isinstance(status, str)
            assert status in ALLOWED_METRIC_STATUSES
            observed_statuses.add(status)

        coverage = criteria.get("coverage_status")
        if coverage is not None:
            assert isinstance(coverage, str)
            assert coverage in ALLOWED_COVERAGE_STATUSES
            observed_coverages.add(coverage)

    assert len(ALLOWED_TOOLS) == 7
    assert {
        "observed",
        "observed_zero",
        "not_observed",
        "ambiguous_identity",
        "withheld",
        "incompatible",
        "insufficient_evidence",
    }.issubset(observed_statuses)
    assert {"complete", "partial", "outside_coverage"}.issubset(observed_coverages)
