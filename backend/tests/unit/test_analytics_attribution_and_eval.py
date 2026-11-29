import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from product_intelligence.application.analytics_eval import evaluate_analytics_attribution
from product_intelligence.domain.analytics import (
    AnalyticsPropertyConfig,
    CatalogAttributionCandidate,
    Ga4FactRecord,
    normalize_ga4_item_variant,
    resolve_ga4_item_identity,
)


def _cand(
    *,
    sp_id: int,
    canon_id: int,
    source_code: str = "woocommerce_demo_eu",
    external_id: str = "1001",
    sku: str | None = "SKU-1",
    product_type: str = "simple",
    variant_attributes: dict[str, str] | None = None,
    title: str = "Demo Product",
) -> CatalogAttributionCandidate:
    return CatalogAttributionCandidate(
        source_product_id=sp_id,
        canonical_product_id=canon_id,
        canonical_title=f"Canonical {title}",
        source_code=source_code,
        external_id=external_id,
        sku=sku,
        product_type=product_type,  # type: ignore[arg-type]
        variant_attributes=variant_attributes,
        title=title,
    )


def test_normalize_ga4_item_variant() -> None:
    assert normalize_ga4_item_variant(None) == ""
    assert normalize_ga4_item_variant("   ") == ""
    assert normalize_ga4_item_variant(" black ") == "black"


def test_resolve_ga4_item_identity_invalid_placeholders() -> None:
    for raw in ("", "   ", "(not set)", "NOT SET", "null", "None", "n/a", "(other)"):
        res = resolve_ga4_item_identity(
            item_id=raw,
            item_variant=None,
            strategy="external_id",
            eligible_candidates=[],
        )
        assert res.status == "invalid"
        assert res.rule == "invalid_identifier"
        assert res.canonical_product_id is None


def test_resolve_ga4_item_identity_exact_and_unmatched() -> None:
    cands = [
        _cand(sp_id=1, canon_id=10, external_id="1004", sku="AUD-DAC-02", title="DAC"),
    ]
    matched = resolve_ga4_item_identity(
        item_id="1004",
        item_variant=None,
        strategy="external_id",
        eligible_candidates=cands,
    )
    assert matched.status == "matched"
    assert matched.canonical_product_id == 10
    assert matched.rule == "exact_external_id"

    matched_sku = resolve_ga4_item_identity(
        item_id="AUD-DAC-02",
        item_variant=None,
        strategy="sku",
        eligible_candidates=cands,
    )
    assert matched_sku.status == "matched"
    assert matched_sku.rule == "exact_sku"

    unmatched = resolve_ga4_item_identity(
        item_id="9999",
        item_variant=None,
        strategy="external_id",
        eligible_candidates=cands,
    )
    assert unmatched.status == "unmatched"
    assert unmatched.rule == "external_id_no_match"


def test_resolve_ga4_item_identity_ambiguity_and_variant_narrowing() -> None:
    cands = [
        _cand(
            sp_id=1,
            canon_id=10,
            external_id="1001",
            sku="AUD-NC-100",
            product_type="variable",
            variant_attributes=None,
            title="Headphones Parent",
        ),
        _cand(
            sp_id=2,
            canon_id=11,
            external_id="1002",
            sku="AUD-NC-100",
            product_type="variation",
            variant_attributes={"color": "black"},
            title="Headphones Black",
        ),
    ]
    # Without variant -> ambiguous
    amb = resolve_ga4_item_identity(
        item_id="AUD-NC-100",
        item_variant=None,
        strategy="sku",
        eligible_candidates=cands,
    )
    assert amb.status == "ambiguous"
    assert amb.canonical_product_id is None

    # With variant="black" -> narrowed to variation (excluding variable parent)
    narrowed = resolve_ga4_item_identity(
        item_id="AUD-NC-100",
        item_variant="black",
        strategy="sku",
        eligible_candidates=cands,
    )
    assert narrowed.status == "matched"
    assert narrowed.canonical_product_id == 11
    assert narrowed.rule == "exact_sku_with_variant"


def test_resolve_ga4_item_identity_variant_conflict() -> None:
    cands = [
        _cand(
            sp_id=2,
            canon_id=11,
            external_id="1002",
            sku="AUD-NC-100-BLK",
            product_type="variation",
            variant_attributes={"color": "black"},
        )
    ]
    conflict = resolve_ga4_item_identity(
        item_id="1002",
        item_variant="silver",
        strategy="external_id",
        eligible_candidates=cands,
    )
    assert conflict.status == "ambiguous"
    assert conflict.rule == "variant_mismatch"

    parent_cand = [
        _cand(
            sp_id=1,
            canon_id=10,
            external_id="1001",
            sku="AUD-NC-100",
            product_type="variable",
            variant_attributes=None,
        )
    ]
    parent_conflict = resolve_ga4_item_identity(
        item_id="1001",
        item_variant="black",
        strategy="external_id",
        eligible_candidates=parent_cand,
    )
    assert parent_conflict.status == "ambiguous"
    assert parent_conflict.rule == "variant_on_variable_parent"


def test_evaluate_analytics_attribution_precision_recall_and_zero_denom(tmp_path: Path) -> None:
    gt_path = tmp_path / "gt.json"
    gt_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "identities": [
                    {
                        "property_code": "ga4_eu",
                        "item_id": "1004",
                        "item_variant": None,
                        "expected_status": "matched",
                        "expected_source_code": "woo_eu",
                        "expected_external_id": "1004",
                    },
                    {
                        "property_code": "ga4_eu",
                        "item_id": "9999",
                        "item_variant": None,
                        "expected_status": "unmatched",
                        "expected_source_code": None,
                        "expected_external_id": None,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    props = [
        AnalyticsPropertyConfig(
            property_code="ga4_eu",
            display_name="EU",
            time_zone="Europe/Madrid",
            currency_code="EUR",
            eligible_source_codes=("woo_eu",),
            item_id_strategy="external_id",
        )
    ]
    cands = [_cand(sp_id=1, canon_id=10, source_code="woo_eu", external_id="1004")]

    # Zero facts -> coverage is None (explicit zero-denominator handling)
    empty_report = evaluate_analytics_attribution(
        ground_truth_path=gt_path,
        properties=props,
        facts=[],
        catalog_candidates=cands,
    )
    assert empty_report.observation_row_coverage is None
    assert empty_report.item_view_weighted_coverage is None
    assert empty_report.missing_identities == (("ga4_eu", "1004", ""), ("ga4_eu", "9999", ""))

    now = datetime.now(UTC)
    facts = [
        Ga4FactRecord(
            id=1,
            property_code="ga4_eu",
            report_definition="daily_item_performance_v1",
            report_date=date(2026, 10, 1),
            item_id="1004",
            item_variant=None,
            normalized_item_variant="",
            currency_code="EUR",
            items_viewed=80,
            items_added_to_cart=10,
            items_purchased=2,
            item_revenue=Decimal("298.00"),
            imported_at=now,
        ),
        Ga4FactRecord(
            id=2,
            property_code="ga4_eu",
            report_definition="daily_item_performance_v1",
            report_date=date(2026, 10, 1),
            item_id="9999",
            item_variant=None,
            normalized_item_variant="",
            currency_code="EUR",
            items_viewed=20,
            items_added_to_cart=1,
            items_purchased=0,
            item_revenue=Decimal("0.00"),
            imported_at=now,
        ),
        # Out-of-universe row must not alter scoped metrics or coverage
        Ga4FactRecord(
            id=3,
            property_code="ga4_eu",
            report_definition="daily_item_performance_v1",
            report_date=date(2026, 10, 1),
            item_id="EXTRA-OUT-OF-UNIVERSE",
            item_variant=None,
            normalized_item_variant="",
            currency_code="EUR",
            items_viewed=500,
            items_added_to_cart=0,
            items_purchased=0,
            item_revenue=Decimal("0.00"),
            imported_at=now,
        ),
    ]
    report = evaluate_analytics_attribution(
        ground_truth_path=gt_path,
        properties=props,
        facts=facts,
        catalog_candidates=cands,
    )
    assert report.missing_identities == ()
    assert report.true_positives == 1
    assert report.false_positives == 0
    assert report.false_negatives == 0
    assert report.precision == 1.0
    assert report.recall == 1.0
    assert report.f1 == 1.0
    assert report.observation_row_coverage == 0.5
    assert report.item_view_weighted_coverage == 0.8


def test_sku_then_external_id_resolves_sku_first_and_falls_back_to_external_id() -> None:
    cands = [
        _cand(sp_id=1, canon_id=10, source_code="zoca-woo-es", external_id="4410", sku="01001"),
        _cand(sp_id=2, canon_id=11, source_code="zoca-woo-es", external_id="4411", sku=None),
        _cand(sp_id=3, canon_id=12, source_code="zoca-woo-es", external_id="4412", sku="DUP-SKU"),
        _cand(sp_id=4, canon_id=13, source_code="zoca-woo-es", external_id="4413", sku="DUP-SKU"),
        _cand(
            sp_id=5,
            canon_id=14,
            source_code="zoca-woo-es",
            external_id="4414",
            sku="OLD-SKU",
            # Inactive historical product should still be attributable
        ),
    ]
    cands[-1] = CatalogAttributionCandidate(
        source_product_id=5,
        canonical_product_id=14,
        canonical_title="Product 5",
        source_code="zoca-woo-es",
        external_id="4414",
        sku="OLD-SKU",
        product_type="simple",
        variant_attributes={},
        title="Product 5",
        is_active=False,
    )

    # 1. Unique numeric SKU (even with leading zero) matches SKU first
    r_sku = resolve_ga4_item_identity(
        item_id="01001",
        item_variant=None,
        strategy="sku_then_external_id",
        eligible_candidates=cands,
    )
    assert r_sku.status == "matched"
    assert r_sku.source_product_id == 1
    assert r_sku.rule == "exact_sku"

    # 2. Product with sku=None falls back to exact external_id
    r_ext = resolve_ga4_item_identity(
        item_id="4411",
        item_variant=None,
        strategy="sku_then_external_id",
        eligible_candidates=cands,
    )
    assert r_ext.status == "matched"
    assert r_ext.source_product_id == 2
    assert r_ext.rule == "exact_external_id"

    # 3. Duplicate SKU fails closed as ambiguous (does NOT fall back to external_id)
    r_dup = resolve_ga4_item_identity(
        item_id="DUP-SKU",
        item_variant=None,
        strategy="sku_then_external_id",
        eligible_candidates=cands,
    )
    assert r_dup.status == "ambiguous"
    assert r_dup.rule == "sku_ambiguous"

    # 4. Inactive historical product still matches
    r_inactive = resolve_ga4_item_identity(
        item_id="OLD-SKU",
        item_variant=None,
        strategy="sku_then_external_id",
        eligible_candidates=cands,
    )
    assert r_inactive.status == "matched"
    assert r_inactive.source_product_id == 5
    assert r_inactive.rule == "exact_sku"


def test_sku_then_external_id_rejects_cross_namespace_collision() -> None:
    cands = [
        _cand(sp_id=1, canon_id=10, source_code="zoca-woo-es", external_id="9001", sku="4411"),
        _cand(sp_id=2, canon_id=11, source_code="zoca-woo-es", external_id="4411", sku=None),
    ]
    res = resolve_ga4_item_identity(
        item_id="4411",
        item_variant=None,
        strategy="sku_then_external_id",
        eligible_candidates=cands,
    )
    assert res.status == "ambiguous"
    assert res.rule == "sku_external_id_collision"
    assert res.source_product_id is None


def test_sku_then_external_id_allows_self_matching_sku_equal_to_own_external_id() -> None:
    cands = [
        _cand(sp_id=1, canon_id=10, source_code="zoca-woo-es", external_id="4411", sku="4411"),
    ]
    res = resolve_ga4_item_identity(
        item_id="4411",
        item_variant=None,
        strategy="sku_then_external_id",
        eligible_candidates=cands,
    )
    assert res.status == "matched"
    assert res.source_product_id == 1
    assert res.rule == "exact_sku"
