from product_intelligence.domain.reconciliation import (
    ProductMatchSnapshot,
    generate_candidate_proposals,
    generate_candidate_proposals_bruteforce,
)


def _snap(
    pid: int,
    source_id: int,
    source_code: str,
    title: str,
    *,
    sku: str | None = None,
    gtin: str | None = None,
    mpn: str | None = None,
    product_type: str = "simple",
    variant_attributes: dict[str, str] | None = None,
    category_name: str | None = None,
) -> ProductMatchSnapshot:
    return ProductMatchSnapshot(
        id=pid,
        source_system_id=source_id,
        source_code=source_code,
        canonical_product_id=pid,
        external_id=str(pid),
        sku=sku,
        gtin=gtin,
        mpn=mpn,
        product_type=product_type,  # type: ignore[arg-type]
        variant_attributes=variant_attributes,
        title=title,
        category_name=category_name,
    )


def test_optimized_candidate_generation_matches_bruteforce_exactly() -> None:
    snapshots = [
        # 1. Exact GTIN match (1 <-> 101)
        _snap(1, 1, "zoca", "HP ProBook 450 G8", sku="HP-1", gtin="0195161123456"),
        _snap(101, 2, "digalco", "HP ProBook 450 G8 Laptop", sku="D-1", gtin="0195161123456"),
        # 2. Conflicting GTIN blocks SKU/title match (2 vs 102)
        _snap(2, 1, "zoca", "Dell Latitude 5420", sku="LAT-5420", gtin="1111111111111"),
        _snap(102, 2, "digalco", "Dell Latitude 5420", sku="LAT-5420", gtin="2222222222222"),
        # 3. Exact MPN + compatible variant (3 <-> 103)
        _snap(
            3,
            1,
            "zoca",
            "ThinkPad T14 Black",
            mpn="MPN-T14",
            variant_attributes={"color": "black"},
        ),
        _snap(
            103,
            2,
            "digalco",
            "Lenovo ThinkPad T14",
            mpn="mpn-t14",
            variant_attributes={"color": "black"},
        ),
        # 4. Incompatible variant blocks MPN match (4 vs 103)
        _snap(
            4,
            1,
            "zoca",
            "ThinkPad T14 Silver",
            mpn="MPN-T14",
            variant_attributes={"color": "silver"},
        ),
        # 5. Exact SKU + normalized title (5 <-> 105), plus duplicate SKU in same source (6)
        _snap(5, 1, "zoca", "Samsung 980 PRO NVMe SSD 1TB", sku="SSD-980-1T"),
        _snap(6, 1, "zoca", "Samsung 980 PRO NVMe SSD 1TB Bulk", sku="SSD-980-1T"),
        _snap(105, 2, "digalco", "Samsung 980 PRO 1TB NVMe SSD", sku="ssd-980-1t"),
        # 6. Normalized title + category (7 <-> 107), missing all codes
        _snap(
            7,
            1,
            "zoca",
            "Logitech MX Master 3S Wireless Mouse",
            category_name="Peripherals",
        ),
        _snap(
            107,
            2,
            "digalco",
            "Logitech MX Master 3S Wireless Mouse",
            category_name="peripherals",
        ),
        # 7. Title match blocked by category mismatch (8 vs 107)
        _snap(
            8,
            1,
            "zoca",
            "Logitech MX Master 3S Wireless Mouse",
            category_name="Keyboards",
        ),
        # 8. Variable vs variation incompatibility (9 vs 109)
        _snap(
            9,
            1,
            "zoca",
            "Configurable Dock",
            sku="DOCK-1",
            product_type="variable",
        ),
        _snap(
            109,
            2,
            "digalco",
            "Configurable Dock",
            sku="DOCK-1",
            product_type="variation",
            variant_attributes={"watt": "90w"},
        ),
        # 9. Missing identifiers and unrelated title (10)
        _snap(10, 1, "zoca", "Unique Legacy Cable XYZ999"),
        # 10. Placeholder MPN "?" and invalid GTIN "0000000000000" across unrelated titles
        _snap(
            11,
            1,
            "zoca",
            "Budget Printer Model A",
            mpn="?",
            gtin="0000000000000",
        ),
        _snap(
            111,
            2,
            "digalco",
            "Gaming Chair Edition B",
            mpn="?",
            gtin="0000000000000",
        ),
        # 11. Shared intra-source family MPN suppressed in both fast & brute-force
        _snap(12, 1, "zoca", "ThinkPad Config Alpha", mpn="FAM-X1"),
        _snap(13, 1, "zoca", "ThinkPad Config Beta", mpn="FAM-X1"),
        _snap(112, 2, "digalco", "ThinkPad Config Gamma", mpn="FAM-X1"),
    ]

    opt_proposals, opt_evals = generate_candidate_proposals(snapshots)
    ref_proposals, ref_evals = generate_candidate_proposals_bruteforce(snapshots)

    assert opt_evals < ref_evals
    opt_tuples = [
        (
            p.left_source_product_id,
            p.right_source_product_id,
            p.evaluation.rule_name,
            p.evaluation.confidence_score,
            p.evaluation.evidence,
        )
        for p in opt_proposals
    ]
    ref_tuples = [
        (
            p.left_source_product_id,
            p.right_source_product_id,
            p.evaluation.rule_name,
            p.evaluation.confidence_score,
            p.evaluation.evidence,
        )
        for p in ref_proposals
    ]
    assert opt_tuples == ref_tuples
    assert len(opt_tuples) > 0
