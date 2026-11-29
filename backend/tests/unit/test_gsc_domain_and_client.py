"""Unit tests for GSC domain URL normalization, attribution, and HTTP client behavior."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import httpx
import pytest

from product_intelligence.domain.gsc import (
    GscCatalogCandidate,
    GscUrlAliasRecord,
    build_gsc_lookup_index,
    compute_ctr,
    compute_weighted_position,
    normalize_url_for_store,
    resolve_gsc_page_url,
)
from product_intelligence.domain.gsc_auth import GscTransportError
from product_intelligence.infrastructure.gsc.client import HttpxGscSearchAnalyticsClient


class _StaticTokenProvider:
    def get_access_token(self) -> str:
        return "gsc-test-token"


def test_normalize_url_strips_fragments_and_tracking_but_enforces_host() -> None:
    allowed = frozenset({"zoca.es", "www.zoca.es"})

    res = normalize_url_for_store(
        "https://ZOCA.ES/producto/hp-elitedesk-800?utm_source=google&gclid=123#specs",
        allowed_hosts=allowed,
    )
    assert res.host_allowed is True
    assert res.host == "zoca.es"
    assert res.normalized_path == "/producto/hp-elitedesk-800/"
    assert res.structural_query == ""

    # Path case is preserved so distinct case-sensitive resources are not collapsed
    upper_res = normalize_url_for_store(
        "https://ZOCA.ES/producto/HP-EliteDesk-800",
        allowed_hosts=allowed,
    )
    assert upper_res.host == "zoca.es"
    assert upper_res.normalized_path == "/producto/HP-EliteDesk-800/"
    assert upper_res.normalized_path != res.normalized_path

    # Pagination query parameter is preserved in structural_query
    paginated = normalize_url_for_store(
        "https://zoca.es/en/refurbished-laptops?product-page=3",
        allowed_hosts=allowed,
    )
    assert paginated.host_allowed is True
    assert paginated.normalized_path == "/en/refurbished-laptops/"
    assert paginated.structural_query == "product-page=3"

    # Cross-host URL is rejected
    foreign = normalize_url_for_store(
        "https://digalco.com/producto/hp-elitedesk-800/",
        allowed_hosts=allowed,
    )
    assert foreign.host_allowed is False


def test_resolve_gsc_page_url_5_buckets_and_ambiguity_guard() -> None:
    canonical_hosts = frozenset({"zoca.es"})
    snapshot_hosts = frozenset({"zoca-local.ddev.site"})
    allowed_catalog = canonical_hosts | snapshot_hosts

    candidates = [
        GscCatalogCandidate(
            source_product_id=1,
            canonical_product_id=101,
            canonical_title="HP EliteDesk 800 G4",
            source_code="zoca_woocommerce",
            external_id="138050",
            sku="HP03051",
            permalink="https://zoca-local.ddev.site/producto/hp-elitedesk-800-g4-es-13851/",
            language_code="es",
        ),
        # Duplicate path collision on purpose
        GscCatalogCandidate(
            source_product_id=2,
            canonical_product_id=102,
            canonical_title="Dup A",
            source_code="zoca_woocommerce",
            external_id="20001",
            sku="DUP1",
            permalink="https://zoca-local.ddev.site/producto/dup-slug/",
            language_code="es",
        ),
        GscCatalogCandidate(
            source_product_id=3,
            canonical_product_id=103,
            canonical_title="Dup B",
            source_code="zoca_woocommerce",
            external_id="20002",
            sku="DUP2",
            permalink="https://zoca-local.ddev.site/producto/dup-slug/",
            language_code="es",
        ),
    ]
    aliases = [
        GscUrlAliasRecord(
            source_product_id=1,
            canonical_product_id=101,
            canonical_title="HP EliteDesk 800 G4",
            source_code="zoca_woocommerce",
            external_id="138050",
            sku="HP03051",
            normalized_path="/fr/produit/hp-elitedesk-800-g4-fr-13851/",
            reference_url="https://zoca.es/fr/produit/hp-elitedesk-800-g4-fr-13851/",
            language_code="fr",
            alias_type="wpml_translation",
            provenance="wpml_trid:46217:post:138064",
        )
    ]
    direct_idx, alias_idx = build_gsc_lookup_index(
        candidates=candidates,
        aliases=aliases,
        allowed_catalog_hosts=allowed_catalog,
    )

    # 1. Direct Spanish match (even with tracking query)
    r_direct = resolve_gsc_page_url(
        raw_page_url="https://zoca.es/producto/hp-elitedesk-800-g4-es-13851/?gclid=abc",
        canonical_hosts=canonical_hosts,
        direct_by_path=direct_idx,
        alias_by_path=alias_idx,
    )
    assert r_direct.classification == "matched_product"
    assert r_direct.match_kind == "direct_permalink"
    assert r_direct.canonical_product_id == 101

    # 2. Verified WPML translation alias
    r_alias = resolve_gsc_page_url(
        raw_page_url="https://zoca.es/fr/produit/hp-elitedesk-800-g4-fr-13851/",
        canonical_hosts=canonical_hosts,
        direct_by_path=direct_idx,
        alias_by_path=alias_idx,
    )
    assert r_alias.classification == "matched_product"
    assert r_alias.match_kind == "wpml_translation"
    assert r_alias.language_code == "fr"
    assert r_alias.canonical_product_id == 101

    # 3. Ambiguous mapping
    r_ambig = resolve_gsc_page_url(
        raw_page_url="https://zoca.es/producto/dup-slug/",
        canonical_hosts=canonical_hosts,
        direct_by_path=direct_idx,
        alias_by_path=alias_idx,
    )
    assert r_ambig.classification == "ambiguous"
    assert r_ambig.canonical_product_id is None

    # 4. Recognized non-product
    r_non_prod = resolve_gsc_page_url(
        raw_page_url="https://zoca.es/ordenadores/mini-pc/?product-page=2",
        canonical_hosts=canonical_hosts,
        direct_by_path=direct_idx,
        alias_by_path=alias_idx,
    )
    assert r_non_prod.classification == "recognized_non_product"

    # 5. Unmatched potential product
    r_pot = resolve_gsc_page_url(
        raw_page_url="https://zoca.es/pt-pt/produto/unknown-item-pt-99999/",
        canonical_hosts=canonical_hosts,
        direct_by_path=direct_idx,
        alias_by_path=alias_idx,
    )
    assert r_pot.classification == "unmatched_potential_product"

    # 6. Cross-host collision guard -> other_unresolved
    r_foreign = resolve_gsc_page_url(
        raw_page_url="https://other-site.example/producto/hp-elitedesk-800-g4-es-13851/",
        canonical_hosts=canonical_hosts,
        direct_by_path=direct_idx,
        alias_by_path=alias_idx,
    )
    assert r_foreign.classification == "other_unresolved"
    assert r_foreign.rule == "host_not_allowed"

    # 7. Host case-insensitivity + fragment + tracking param on verified WPML alias
    r_alias_case = resolve_gsc_page_url(
        raw_page_url="https://ZOCA.ES/fr/produit/hp-elitedesk-800-g4-fr-13851?utm_source=x#top",
        canonical_hosts=canonical_hosts,
        direct_by_path=direct_idx,
        alias_by_path=alias_idx,
    )
    assert r_alias_case.classification == "matched_product"
    assert r_alias_case.canonical_product_id == 101

    # 8. WPML display-as-translated fallback (/en/producto/<es-slug>/) must NOT fuzzy-match
    r_fallback = resolve_gsc_page_url(
        raw_page_url="https://zoca.es/en/producto/hp-elitedesk-800-g4-es-13851/",
        canonical_hosts=canonical_hosts,
        direct_by_path=direct_idx,
        alias_by_path=alias_idx,
    )
    assert r_fallback.classification == "unmatched_potential_product"


def test_ctr_and_impression_weighted_position_math() -> None:
    assert compute_ctr(0, 0) is None
    assert compute_weighted_position(Decimal("0"), 0) is None
    assert compute_ctr(15, 300) == pytest.approx(0.05)
    # Day 1: 100 impr @ pos 2.0 (200); Day 2: 300 impr @ pos 6.0 (1800) -> weighted = 2000/400 = 5.0
    assert compute_weighted_position(Decimal("2000"), 400) == pytest.approx(5.0)


@pytest.mark.asyncio
async def test_gsc_client_retries_429_and_parses_rows() -> None:
    attempts = 0
    sleep_delays: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        sleep_delays.append(delay)

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "1"})
        return httpx.Response(
            200,
            json={
                "responseAggregationType": "byPage",
                "rows": [
                    {
                        "keys": ["2026-11-09", "https://zoca.es/producto/item-1/"],
                        "clicks": 3,
                        "impressions": 50,
                        "ctr": 0.06,
                        "position": 4.5,
                    }
                ],
            },
        )

    client = HttpxGscSearchAnalyticsClient(
        token_provider=_StaticTokenProvider(),
        transport=httpx.MockTransport(_handler),
        max_retries=2,
        sleep_fn=_fake_sleep,
    )
    page = await client.query_search_analytics_page(
        site_url="https://zoca.es/",
        date_start=date(2026, 11, 9),
        date_end=date(2026, 11, 15),
        dimensions=("date", "page"),
        search_type="web",
        data_state="final",
        aggregation_type="byPage",
        row_limit=25000,
        start_row=0,
    )
    assert attempts == 2
    assert sleep_delays == [1.0]
    assert page.response_aggregation_type == "byPage"
    assert len(page.rows) == 1
    assert page.rows[0].clicks == 3
    assert page.rows[0].impressions == 50
    assert page.rows[0].reported_position == Decimal("4.5000")


@pytest.mark.asyncio
async def test_gsc_client_fails_immediately_on_403() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"message": "Forbidden"}})

    client = HttpxGscSearchAnalyticsClient(
        token_provider=_StaticTokenProvider(),
        transport=httpx.MockTransport(_handler),
        max_retries=3,
    )
    with pytest.raises(GscTransportError, match="HTTP 403: Forbidden"):
        await client.query_search_analytics_page(
            site_url="https://zoca.es/",
            date_start=date(2026, 11, 9),
            date_end=date(2026, 11, 15),
            dimensions=("date", "page"),
            search_type="web",
            data_state="final",
            aggregation_type="byPage",
            row_limit=25000,
            start_row=0,
        )
