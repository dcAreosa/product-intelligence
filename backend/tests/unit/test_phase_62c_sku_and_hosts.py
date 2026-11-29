"""Unit tests for Phase 6.2C SKU normalization policies and configurable WPML prefixes."""

from __future__ import annotations

from product_intelligence.domain.ads import (
    AdsCatalogCandidate,
    build_ads_sku_index,
    resolve_ads_product_sku,
)
from product_intelligence.domain.analytics import (
    CatalogAttributionCandidate,
    resolve_ga4_item_identity,
)
from product_intelligence.domain.gsc import is_potential_product_path
from product_intelligence.domain.products import normalize_sku_with_policy


def test_ga4_exact_trimmed_policy_distinguishes_case_and_respects_upper_override() -> None:
    candidates = [
        CatalogAttributionCandidate(
            source_product_id=1,
            canonical_product_id=101,
            canonical_title="Widget Mixed Case",
            source_code="store_a",
            external_id="10",
            sku="Abc-1",
            product_type="simple",
            variant_attributes=None,
            title="Widget Mixed Case",
            is_active=True,
        ),
        CatalogAttributionCandidate(
            source_product_id=2,
            canonical_product_id=102,
            canonical_title="Widget Lower Case",
            source_code="store_a",
            external_id="20",
            sku="abc-1",
            product_type="simple",
            variant_attributes=None,
            title="Widget Lower Case",
            is_active=True,
        ),
    ]

    exact_res = resolve_ga4_item_identity(
        item_id="Abc-1",
        item_variant=None,
        strategy="sku",
        eligible_candidates=candidates,
    )
    assert exact_res.status == "matched"
    assert exact_res.source_product_id == 1

    miss_res = resolve_ga4_item_identity(
        item_id="ABC-1",
        item_variant=None,
        strategy="sku",
        eligible_candidates=candidates,
    )
    assert miss_res.status == "unmatched"

    upper_collision = resolve_ga4_item_identity(
        item_id="ABC-1",
        item_variant=None,
        strategy="sku",
        eligible_candidates=candidates,
        sku_normalization_policy="upper_trimmed",
    )
    assert upper_collision.status == "ambiguous"


def test_ads_upper_trimmed_policy_scopes_to_eligible_sources_and_flags_case_collision() -> None:
    assert normalize_sku_with_policy("  ab-12 ", "exact_trimmed") == "ab-12"
    assert normalize_sku_with_policy("  ab-12 ", "upper_trimmed") == "AB-12"
    assert normalize_sku_with_policy("   ", "upper_trimmed") is None

    candidates = [
        AdsCatalogCandidate(
            source_product_id=1,
            canonical_product_id=101,
            canonical_title="Adapter A",
            source_code="store_a",
            external_id="1",
            sku="Abc-1",
            is_active=True,
        ),
        AdsCatalogCandidate(
            source_product_id=2,
            canonical_product_id=102,
            canonical_title="Adapter B",
            source_code="store_a",
            external_id="2",
            sku="abc-1",
            is_active=True,
        ),
        AdsCatalogCandidate(
            source_product_id=3,
            canonical_product_id=103,
            canonical_title="Other Store Adapter",
            source_code="store_b",
            external_id="3",
            sku="ONLY-B",
            is_active=True,
        ),
    ]

    idx = build_ads_sku_index(candidates, ["store_a"])
    assert "ONLY-B" not in idx
    assert resolve_ads_product_sku("only-b", idx).match_status == "unmatched"

    collision = resolve_ads_product_sku("abc-1", idx)
    assert collision.match_status == "ambiguous"
    assert collision.candidate_canonical_ids == (101, 102)

    exact_idx = build_ads_sku_index(
        candidates,
        ["store_a"],
        sku_normalization_policy="exact_trimmed",
    )
    exact_hit = resolve_ads_product_sku(
        "Abc-1",
        exact_idx,
        sku_normalization_policy="exact_trimmed",
    )
    assert exact_hit.match_status == "matched"
    assert exact_hit.source_product_id == 1


def test_is_potential_product_path_supports_configurable_store_prefixes() -> None:
    assert is_potential_product_path("/producto/item-1/") is True
    assert is_potential_product_path("/catalog/item-1/") is False
    assert (
        is_potential_product_path(
            "/catalog/item-1/",
            prefixes=("/catalog/", "/fr/boutique/"),
        )
        is True
    )


def test_zoca_and_digalco_host_validation_supports_localized_urls_and_rejects_cross_store() -> None:
    from product_intelligence.domain.gsc import normalize_url_for_store
    from product_intelligence.infrastructure.config import Settings

    settings = Settings()
    zoca_canon, zoca_local = settings.resolve_woo_hosts("zoca_woocommerce")
    digalco_canon, digalco_local = settings.resolve_woo_hosts("digalco_woocommerce")
    zoca_allowed = frozenset(zoca_canon + zoca_local)
    digalco_allowed = frozenset(digalco_canon + digalco_local)

    # Digalco canonical, local, and localized URLs accepted under Digalco hosts
    for url in (
        "https://digalco.com/tienda/disco-duro-35-sata-320-gb-reacondicionado-es-5952/",
        "https://digalco.com/en/tienda/sample-compact-desktop-en-11230/",
        "https://digalco.com/pt-pt/produto/sample-2in1-tablet-pt-14603-bundle/",
        "https://digalco-local.ddev.site/tienda/disco-duro-35-sata-320-gb-reacondicionado-es-5952/",
    ):
        norm = normalize_url_for_store(url, allowed_hosts=digalco_allowed)
        assert norm.host_allowed is True

    # Zoca canonical, local, and localized URLs accepted under Zoca hosts
    for url in (
        "https://zoca.es/producto/ssd480/",
        "https://www.zoca.es/fr/produit/ssd480-fr/",
        "https://zoca-local.ddev.site/en/producto/ssd480-en/",
    ):
        norm = normalize_url_for_store(url, allowed_hosts=zoca_allowed)
        assert norm.host_allowed is True

    # Cross-store host rejection: Digalco must reject Zoca hosts and vice versa
    for rogue_for_digalco in (
        "https://zoca.es/producto/ssd480/",
        "https://www.zoca.es/en/producto/ssd480/",
        "https://zoca-local.ddev.site/tienda/foo/",
    ):
        assert (
            normalize_url_for_store(rogue_for_digalco, allowed_hosts=digalco_allowed).host_allowed
            is False
        )

    for rogue_for_zoca in (
        "https://digalco.com/tienda/disco-duro-35-sata-320-gb-reacondicionado-es-5952/",
        "https://digalco.com/en/tienda/sample-compact-desktop-en-11230/",
        "https://digalco-local.ddev.site/tienda/foo/",
    ):
        assert (
            normalize_url_for_store(rogue_for_zoca, allowed_hosts=zoca_allowed).host_allowed
            is False
        )
