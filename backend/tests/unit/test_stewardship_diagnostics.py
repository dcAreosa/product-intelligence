import json

import pytest

from product_intelligence.domain.analytics import (
    AnalyticsValidationError,
    CatalogAttributionCandidate,
    Ga4ItemClassificationConfig,
    Ga4ItemClassificationRule,
    build_ga4_candidate_index,
    classify_ga4_item_observation,
    resolve_ga4_item_identity,
    validate_ga4_classification_pattern,
)
from product_intelligence.domain.stewardship import (
    IntraStoreDuplicateMember,
    classify_duplicate_structural_pattern,
    extract_translation_map_languages,
    normalize_intra_store_identifier,
)
from product_intelligence.infrastructure.config import Settings


def _make_member(
    *,
    sp_id: int,
    sku: str | None = "DUP-001",
    dcat: str | None = "1001",
    langs: tuple[str, ...] = (),
    aliases: int = 0,
    language_code: str | None = "es",
) -> IntraStoreDuplicateMember:
    return IntraStoreDuplicateMember(
        source_product_id=sp_id,
        canonical_product_id=sp_id,
        external_id=str(1000 + sp_id),
        sku=sku,
        dcatalogo_id=dcat,
        title=f"Product {sp_id}",
        primary_thumbnail_url=None,
        status="publish",
        stock_status="instock",
        stock_quantity=5,
        is_active=True,
        language_code=language_code,
        permalink=f"https://example.test/producto/p-{sp_id}/",
        active_alias_count=aliases,
        localized_aliases=(),
        translation_map_languages=langs,
        translation_map_size=len(langs),
        reconciliation_decision_count=0,
    )


def test_ga4_classification_pattern_validation_enforces_anchors_and_bounds() -> None:
    compiled = validate_ga4_classification_pattern("^AMP[0-9]+$")
    assert compiled.fullmatch("AMP00140") is not None
    assert compiled.fullmatch("AMP00140X") is None
    assert compiled.fullmatch("XAMP00140") is None

    with pytest.raises(AnalyticsValidationError, match="anchored"):
        validate_ga4_classification_pattern("AMP[0-9]+")

    with pytest.raises(AnalyticsValidationError, match="nested quantifiers"):
        validate_ga4_classification_pattern("^(a+)+$")

    with pytest.raises(AnalyticsValidationError, match="exceeds max"):
        validate_ga4_classification_pattern("^" + ("A" * 130) + "$")


def test_ga4_classification_is_property_scoped_and_independent_of_attribution() -> None:
    rule = Ga4ItemClassificationRule(
        property_code="store-a-ga4",
        rule_name="store_a_addons",
        classification="supplementary_addon",
        item_id_pattern="^AMP[0-9]+$",
        label="Supplementary add-on option",
        provenance="Verified local storefront add-on convention",
        parent_sku_source="item_variant",
    )
    cfg = Ga4ItemClassificationConfig.from_rules([rule])

    candidates = [
        CatalogAttributionCandidate(
            source_product_id=1,
            canonical_product_id=10,
            canonical_title="Laptop A",
            source_code="store_a",
            external_id="101",
            sku="PARENT-OK",
            product_type="simple",
            variant_attributes=None,
            title="Laptop A",
        ),
        CatalogAttributionCandidate(
            source_product_id=2,
            canonical_product_id=20,
            canonical_title="Dup Laptop 1",
            source_code="store_a",
            external_id="102",
            sku="PARENT-DUP",
            product_type="simple",
            variant_attributes=None,
            title="Dup Laptop 1",
        ),
        CatalogAttributionCandidate(
            source_product_id=3,
            canonical_product_id=21,
            canonical_title="Dup Laptop 2",
            source_code="store_a",
            external_id="103",
            sku="PARENT-DUP",
            product_type="simple",
            variant_attributes=None,
            title="Dup Laptop 2",
        ),
    ]
    by_sku, _ = build_ga4_candidate_index(candidates)

    # Matching rule on configured property with uniquely resolved parent SKU
    res_ok = classify_ga4_item_observation(
        property_code="store-a-ga4",
        item_id="AMP00140",
        item_variant="PARENT-OK",
        config=cfg,
        by_sku=by_sku,
    )
    assert res_ok.classification == "supplementary_addon"
    assert res_ok.rule_name == "store_a_addons"
    assert res_ok.parent_sku_evidence is not None
    assert res_ok.parent_sku_evidence.observed_parent_sku == "PARENT-OK"
    assert res_ok.parent_sku_evidence.resolution_status == "resolved"
    assert res_ok.parent_sku_evidence.canonical_product_id == 10

    # Attribution status itself remains strictly unmatched
    attr = resolve_ga4_item_identity(
        item_id="AMP00140",
        item_variant="PARENT-OK",
        strategy="sku",
        eligible_candidates=candidates,
    )
    assert attr.status == "unmatched"
    assert attr.canonical_product_id is None

    # Ambiguous parent SKU must NOT assert a resolved relationship
    res_amb = classify_ga4_item_observation(
        property_code="store-a-ga4",
        item_id="AMP00140",
        item_variant="PARENT-DUP",
        config=cfg,
        by_sku=by_sku,
    )
    assert res_amb.parent_sku_evidence is not None
    assert res_amb.parent_sku_evidence.resolution_status == "ambiguous"
    assert res_amb.parent_sku_evidence.canonical_product_id is None

    # Missing parent SKU must remain unmatched
    res_missing = classify_ga4_item_observation(
        property_code="store-a-ga4",
        item_id="AMP00140",
        item_variant="MISSING-SKU",
        config=cfg,
        by_sku=by_sku,
    )
    assert res_missing.parent_sku_evidence is not None
    assert res_missing.parent_sku_evidence.resolution_status == "unmatched"
    assert res_missing.parent_sku_evidence.canonical_product_id is None

    # Non-matching identifier stays unclassified
    res_nonmatch = classify_ga4_item_observation(
        property_code="store-a-ga4",
        item_id="MS00200-BDL001",
        item_variant=None,
        config=cfg,
        by_sku=by_sku,
    )
    assert res_nonmatch.classification == "unclassified"

    # Another property without rules must NOT match AMP00140 (no universal AMP assumption)
    res_other_prop = classify_ga4_item_observation(
        property_code="store-b-ga4",
        item_id="AMP00140",
        item_variant="PARENT-OK",
        config=cfg,
        by_sku=by_sku,
    )
    assert res_other_prop.classification == "unclassified"


def test_settings_validates_ga4_classification_rules_json() -> None:
    valid_json = json.dumps(
        [
            {
                "property_code": "demo-ga4",
                "rule_name": "demo_addons",
                "classification": "supplementary_addon",
                "item_id_pattern": "^AMP[0-9]+$",
                "label": "Supplementary add-on",
                "provenance": "Test provenance",
                "parent_sku_source": "item_variant",
            }
        ]
    )
    s = Settings(ga4_item_classification_rules_json=valid_json)
    cfg = s.parse_ga4_item_classification_config()
    assert len(cfg.rules_for_property("demo-ga4")) == 1
    assert len(cfg.rules_for_property("other-ga4")) == 0

    with pytest.raises(ValueError, match="anchored"):
        Settings(
            ga4_item_classification_rules_json=json.dumps(
                [
                    {
                        "property_code": "demo-ga4",
                        "rule_name": "bad",
                        "item_id_pattern": "AMP[0-9]+",
                        "label": "Bad",
                        "provenance": "Bad",
                    }
                ]
            )
        )


def test_structural_pattern_classification_distinguishes_localization_vs_same_lang() -> None:
    # Linked 5-lang primary vs singleton map with 0 aliases -> suspected_localization_anomaly
    p1, expl1 = classify_duplicate_structural_pattern(
        [
            _make_member(sp_id=1, langs=("en", "es", "fr", "it", "pt-pt"), aliases=4),
            _make_member(sp_id=2, langs=("es",), aliases=0),
        ]
    )
    assert p1 == "suspected_localization_anomaly"
    assert "does not conclusively establish" in expl1

    # Two same-language listings without multi-lang vs singleton split
    p2, _ = classify_duplicate_structural_pattern(
        [
            _make_member(sp_id=3, langs=("es",), aliases=2),
            _make_member(sp_id=4, langs=("es",), aliases=1),
        ]
    )
    assert p2 == "duplicate_same_language_listing"

    # No translation metadata or language_code
    p3, _ = classify_duplicate_structural_pattern(
        [
            _make_member(sp_id=5, langs=(), aliases=0, language_code=None),
            _make_member(sp_id=6, langs=(), aliases=0, language_code=None),
        ]
    )
    assert p3 == "unclassified_duplicate"

    assert normalize_intra_store_identifier("  sku-1 ") == "SKU-1"
    assert normalize_intra_store_identifier("   ") is None
    assert extract_translation_map_languages({"es": "10", "fr": "11", "pt-pt": 12}) == (
        "es",
        "fr",
        "pt-pt",
    )
