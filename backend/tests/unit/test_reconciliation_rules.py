from decimal import Decimal
from pathlib import Path

from product_intelligence.application.reconciliation_eval import evaluate_against_ground_truth
from product_intelligence.domain.products import ProductType
from product_intelligence.domain.reconciliation import (
    ProductMatchSnapshot,
    evaluate_product_pair,
    generate_candidate_proposals,
    is_valid_gtin,
    is_valid_mpn_or_sku,
    validate_canonical_group_merge,
)


def _snap(
    *,
    id: int,
    source_system_id: int,
    source_code: str = "woo_eu",
    canonical_product_id: int | None = None,
    external_id: str = "p1",
    sku: str | None = None,
    gtin: str | None = None,
    mpn: str | None = None,
    product_type: ProductType = "simple",
    variant_attributes: dict[str, str] | None = None,
    title: str = "Alpine Trail Running Shoe",
    category_name: str | None = "Footwear",
) -> ProductMatchSnapshot:
    return ProductMatchSnapshot(
        id=id,
        source_system_id=source_system_id,
        source_code=source_code,
        canonical_product_id=canonical_product_id if canonical_product_id is not None else id,
        external_id=external_id,
        sku=sku,
        gtin=gtin,
        mpn=mpn,
        product_type=product_type,
        variant_attributes=variant_attributes,
        title=title,
        category_name=category_name,
    )


def test_same_source_never_matches() -> None:
    left = _snap(id=1, source_system_id=1, gtin="4006381333931")
    right = _snap(id=2, source_system_id=1, gtin="4006381333931")
    assert evaluate_product_pair(left, right) is None


def test_exact_gtin_matches_with_high_confidence() -> None:
    left = _snap(
        id=1,
        source_system_id=1,
        source_code="woo_eu",
        gtin="4006381333931",
        title="Aero Knit Runner EU",
    )
    right = _snap(
        id=2,
        source_system_id=2,
        source_code="woo_us",
        gtin="4006381333931",
        title="Aero Knit Running Shoe US",
    )
    match = evaluate_product_pair(left, right)
    assert match is not None
    assert match.rule_name == "exact_gtin"
    assert match.confidence_score == Decimal("0.980")
    assert match.evidence["gtin"] == "4006381333931"


def test_gtin_conflict_blocks_sku_and_title_match() -> None:
    left = _snap(
        id=1,
        source_system_id=1,
        sku="SAME-SKU",
        gtin="1111111111111",
        title="Merino Crew Sock",
    )
    right = _snap(
        id=2,
        source_system_id=2,
        sku="SAME-SKU",
        gtin="2222222222222",
        title="Merino Crew Sock",
    )
    assert evaluate_product_pair(left, right) is None


def test_exact_mpn_and_variant_matches() -> None:
    left = _snap(
        id=1,
        source_system_id=1,
        mpn="MPN-TRAIL-42",
        product_type="variation",
        variant_attributes={"color": "slate", "size": "42"},
        title="Summit Trail Boot Slate 42",
    )
    right = _snap(
        id=2,
        source_system_id=2,
        mpn="mpn-trail-42",
        product_type="variation",
        variant_attributes={"color": "slate", "size": "42"},
        title="Summit Trail Hiking Boot Slate EU42",
    )
    match = evaluate_product_pair(left, right)
    assert match is not None
    assert match.rule_name == "exact_mpn_and_variant"
    assert match.confidence_score == Decimal("0.930")


def test_sku_collision_with_unrelated_title_does_not_match() -> None:
    left = _snap(
        id=1,
        source_system_id=1,
        sku="COLLISION-100",
        title="Waterproof Hardshell Jacket",
    )
    right = _snap(
        id=2,
        source_system_id=2,
        sku="COLLISION-100",
        title="Titanium Camping Mug",
    )
    assert evaluate_product_pair(left, right) is None


def test_sku_and_similar_title_matches() -> None:
    left = _snap(
        id=1,
        source_system_id=1,
        sku="PACK-24L",
        title="Ridge Daypack 24L Charcoal",
    )
    right = _snap(
        id=2,
        source_system_id=2,
        sku="pack-24l",
        title="Ridge 24L Daypack Charcoal Edition",
    )
    match = evaluate_product_pair(left, right)
    assert match is not None
    assert match.rule_name == "exact_sku_and_normalized_title"
    assert match.confidence_score == Decimal("0.880")


def test_variable_never_matches_variation() -> None:
    parent = _snap(
        id=1,
        source_system_id=1,
        sku="SHOE-FAM",
        gtin="4006381333931",
        product_type="variable",
        title="Alpine Runner",
    )
    variation = _snap(
        id=2,
        source_system_id=2,
        sku="SHOE-FAM",
        gtin="4006381333931",
        product_type="variation",
        variant_attributes={"size": "42"},
        title="Alpine Runner - 42",
    )
    assert evaluate_product_pair(parent, variation) is None


def test_variant_attribute_mismatch_never_matches() -> None:
    left = _snap(
        id=1,
        source_system_id=1,
        mpn="MPN-BOOT",
        product_type="variation",
        variant_attributes={"size": "42"},
        title="Alpine Boot",
    )
    right = _snap(
        id=2,
        source_system_id=2,
        mpn="MPN-BOOT",
        product_type="variation",
        variant_attributes={"size": "43"},
        title="Alpine Boot",
    )
    assert evaluate_product_pair(left, right) is None


def test_normalized_title_and_category_matches_when_same_category() -> None:
    left = _snap(
        id=1,
        source_system_id=1,
        title="Ultralight Carbon Trekking Poles",
        category_name="Gear",
    )
    right = _snap(
        id=2,
        source_system_id=2,
        title="Ultralight Carbon Trekking Poles",
        category_name="gear",
    )
    match = evaluate_product_pair(left, right)
    assert match is not None
    assert match.rule_name == "normalized_title_and_category"
    assert match.confidence_score == Decimal("0.780")


def test_evaluate_against_ground_truth_computes_metrics(tmp_path: Path) -> None:
    gt_file = tmp_path / "gt.json"
    gt_file.write_text(
        """
        {
          "equivalent_pairs": [
            {
              "left": {"source_code": "woo_eu", "external_id": "e1"},
              "right": {"source_code": "woo_us", "external_id": "u1"}
            },
            {
              "left": {"source_code": "woo_eu", "external_id": "e2"},
              "right": {"source_code": "woo_us", "external_id": "u2"}
            }
          ]
        }
        """,
        encoding="utf-8",
    )
    snapshots = [
        _snap(
            id=1,
            source_system_id=1,
            source_code="woo_eu",
            canonical_product_id=10,
            external_id="e1",
        ),
        _snap(
            id=2,
            source_system_id=2,
            source_code="woo_us",
            canonical_product_id=10,
            external_id="u1",
        ),
        _snap(
            id=3,
            source_system_id=1,
            source_code="woo_eu",
            canonical_product_id=20,
            external_id="e2",
        ),
        _snap(
            id=4,
            source_system_id=2,
            source_code="woo_us",
            canonical_product_id=30,
            external_id="u2",
        ),
        _snap(
            id=5,
            source_system_id=2,
            source_code="woo_us",
            canonical_product_id=40,
            external_id="u3",
        ),
    ]
    report = evaluate_against_ground_truth(
        gt_file,
        snapshots,
        candidate_pairs=[(1, 2), (3, 5)],
    )
    assert report.ground_truth_pairs == 2
    assert report.proposed_candidates.true_positives == 1
    assert report.proposed_candidates.false_positives == 1
    assert report.proposed_candidates.false_negatives == 1
    assert report.proposed_candidates.precision == 0.5
    assert report.proposed_candidates.recall == 0.5
    assert report.confirmed_links.true_positives == 1
    assert report.confirmed_links.false_positives == 0
    assert report.confirmed_links.false_negatives == 1


def test_validate_canonical_group_merge_blocks_conflicts() -> None:
    eu_a = _snap(id=1, source_system_id=1, source_code="woo_eu", gtin="1111111111111", mpn="M1")
    us_b = _snap(id=2, source_system_id=2, source_code="woo_us", gtin="1111111111111", mpn="M1")
    uk_c_gtin = _snap(
        id=3, source_system_id=3, source_code="woo_uk", gtin="2222222222222", mpn="M1"
    )
    uk_c_mpn = _snap(id=4, source_system_id=3, source_code="woo_uk", gtin=None, mpn="M2")
    uk_c_var = _snap(
        id=5,
        source_system_id=3,
        source_code="woo_uk",
        product_type="variation",
        variant_attributes={"size": "42"},
    )
    eu_dup = _snap(id=6, source_system_id=1, source_code="woo_eu", gtin="1111111111111")

    assert validate_canonical_group_merge([eu_a], [us_b], set()) is None
    assert validate_canonical_group_merge([eu_a, us_b], [uk_c_gtin], set()) is not None
    assert validate_canonical_group_merge([eu_a, us_b], [uk_c_mpn], set()) is not None
    assert validate_canonical_group_merge([eu_a, us_b], [uk_c_var], set()) is not None
    assert validate_canonical_group_merge([eu_a, us_b], [eu_dup], set()) is not None
    assert (
        validate_canonical_group_merge(
            [eu_a, us_b],
            [_snap(id=7, source_system_id=3)],
            {frozenset({1, 7})},
        )
        is not None
    )


def test_evaluate_against_ground_truth_ignores_unrelated_sources_and_reports_missing(
    tmp_path: Path,
) -> None:
    gt_file = tmp_path / "gt.json"
    gt_file.write_text(
        """
        {
          "equivalent_pairs": [
            {
              "left": {"source_code": "woo_eu", "external_id": "e1"},
              "right": {"source_code": "woo_us", "external_id": "u1"}
            },
            {
              "left": {"source_code": "woo_eu", "external_id": "e2"},
              "right": {"source_code": "woo_us", "external_id": "u2"}
            }
          ]
        }
        """,
        encoding="utf-8",
    )
    snapshots = [
        _snap(
            id=1,
            source_system_id=1,
            source_code="woo_eu",
            canonical_product_id=10,
            external_id="e1",
        ),
        _snap(
            id=2,
            source_system_id=2,
            source_code="woo_us",
            canonical_product_id=10,
            external_id="u1",
        ),
        # Unrelated third source pair that should be excluded from evaluation universe
        _snap(
            id=99,
            source_system_id=3,
            source_code="other_src",
            canonical_product_id=99,
            external_id="x1",
        ),
        _snap(
            id=100,
            source_system_id=4,
            source_code="other_src_2",
            canonical_product_id=99,
            external_id="y1",
        ),
    ]
    report = evaluate_against_ground_truth(
        gt_file,
        snapshots,
        candidate_pairs=[(1, 2), (99, 100)],
    )
    assert report.evaluated_sources == ("woo_eu", "woo_us")
    assert report.proposed_candidates.true_positives == 1
    assert report.proposed_candidates.false_positives == 0
    assert report.proposed_candidates.false_negatives == 1
    assert report.missing_ground_truth_records == (("woo_eu", "e2"), ("woo_us", "u2"))


def test_evaluate_against_ground_truth_scopes_by_fixture_universe_within_same_source(
    tmp_path: Path,
) -> None:
    eu_fix = tmp_path / "eu.json"
    us_fix = tmp_path / "us.json"
    gt_file = tmp_path / "gt.json"
    eu_fix.write_text(
        '{"source": {"code": "woo_eu"}, "products": [{"external_id": "e1"}]}',
        encoding="utf-8",
    )
    us_fix.write_text(
        '{"source": {"code": "woo_us"}, "products": [{"external_id": "u1"}]}',
        encoding="utf-8",
    )
    gt_file.write_text(
        """
        {
          "equivalent_pairs": [
            {
              "left": {"source_code": "woo_eu", "external_id": "e1"},
              "right": {"source_code": "woo_us", "external_id": "u1"}
            }
          ]
        }
        """,
        encoding="utf-8",
    )
    snapshots = [
        _snap(
            id=1,
            source_system_id=1,
            source_code="woo_eu",
            canonical_product_id=10,
            external_id="e1",
        ),
        _snap(
            id=2,
            source_system_id=2,
            source_code="woo_us",
            canonical_product_id=10,
            external_id="u1",
        ),
        # Extra unrelated product under the SAME evaluated source_code woo_us
        _snap(
            id=99,
            source_system_id=2,
            source_code="woo_us",
            canonical_product_id=99,
            external_id="u_extra",
        ),
    ]
    report = evaluate_against_ground_truth(
        gt_file,
        snapshots,
        candidate_pairs=[(1, 2), (1, 99)],
        fixture_paths=[eu_fix, us_fix],
    )
    assert report.missing_ground_truth_records == ()
    assert report.proposed_candidates.true_positives == 1
    assert report.proposed_candidates.false_positives == 0
    assert report.proposed_candidates.false_negatives == 0


def test_rejects_placeholder_and_malformed_identifiers() -> None:
    for bad_gtin in (None, "", "   ", "00000000", "0000000000000", "1234567", "400638133393X"):
        assert not is_valid_gtin(bad_gtin)
    for bad_code in (None, "", "?", "???", "¿", "N/A", "null", "000", "sin mpn", "Generico", "x"):
        assert not is_valid_mpn_or_sku(bad_code)
    for good_code in ("M1", "2YW27AV", "MPN-42", "SSD480SATA25"):
        assert is_valid_mpn_or_sku(good_code)

    left = _snap(
        id=1,
        source_system_id=1,
        source_code="zoca",
        mpn="?",
        sku="N/A",
        gtin="0000000000000",
        title="Completely Unrelated Item A",
    )
    right = _snap(
        id=2,
        source_system_id=2,
        source_code="digalco",
        mpn="?",
        sku="N/A",
        gtin="0000000000000",
        title="Completely Unrelated Item B",
    )
    assert evaluate_product_pair(left, right) is None

    # Placeholder MPNs/GTINs must not falsely block a canonical merge either.
    assert validate_canonical_group_merge([left], [right], rejected_pairs=set()) is None


def test_suppresses_shared_intra_source_model_family_mpn_without_losing_corroborated_pairs() -> (
    None
):
    snapshots = [
        # Store 1 shares chassis MPN "2YW27AV" across two distinct configs
        _snap(
            id=1,
            source_system_id=1,
            source_code="zoca",
            mpn="2YW27AV",
            sku="HP-840-I5",
            title="HP EliteBook 840 G6 i5 16GB 256GB",
        ),
        _snap(
            id=2,
            source_system_id=1,
            source_code="zoca",
            mpn="2YW27AV",
            sku="HP-840-I7",
            title="HP EliteBook 840 G6 i7 32GB 512GB",
        ),
        # Store 2 has a matching i5 unit (matches SKU + title) and a different Celeron unit
        _snap(
            id=3,
            source_system_id=2,
            source_code="digalco",
            mpn="2YW27AV",
            sku="HP-840-I5",
            title="HP EliteBook 840 G6 i5 16GB 256GB NVMe",
        ),
        # Store 1 & 2 share a truly unique MPN on another model
        _snap(
            id=4,
            source_system_id=1,
            source_code="zoca",
            mpn="UNIQ-9001",
            sku="Z-UNIQ",
            title="Unique Workstation Model X",
        ),
        _snap(
            id=5,
            source_system_id=2,
            source_code="digalco",
            mpn="UNIQ-9001",
            sku="D-UNIQ",
            title="Different Word Workstation Model X",
        ),
    ]

    proposals, _ = generate_candidate_proposals(snapshots)
    pair_rules = {
        (p.left_source_product_id, p.right_source_product_id): p.evaluation.rule_name
        for p in proposals
    }
    # (1, 3) is still matched via SKU + normalized title, (2, 3) is NOT falsely matched via MPN.
    assert pair_rules == {
        (1, 3): "exact_sku_and_normalized_title",
        (4, 5): "exact_mpn_and_variant",
    }
