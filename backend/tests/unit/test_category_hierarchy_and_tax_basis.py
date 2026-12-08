"""Unit tests for category hierarchy resolution, normalization, and WooCommerce metadata sync."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import cast

import httpx
import pytest

from product_intelligence.application.woocommerce_metadata_sync import (
    WooCommerceMetadataSyncService,
)
from product_intelligence.domain.categories import (
    CategoryHierarchyInput,
    CategoryHierarchyUpsertOutcome,
    NormalizedCategoryMetadata,
    PriceTaxBasis,
    PriceTaxBasisUpdateOutcome,
    SourceMetadataRepository,
    normalize_woocommerce_category,
    resolve_category_hierarchy,
)
from product_intelligence.domain.woocommerce import (
    WooCommerceMetadataClient,
    WooCommercePage,
    WooCommerceSourceConfig,
    WooCommerceTaxSettingsProbe,
)
from product_intelligence.infrastructure.woocommerce.client import (
    DEFAULT_CATEGORY_SYNC_FIELDS,
    HttpxWooCommerceClient,
)

_SYNCED_AT = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)


def test_resolve_category_hierarchy_distinguishes_unknown_root_resolved_missing_self_cycle() -> (
    None
):
    rows = [
        # Unknown hierarchy (never synced)
        CategoryHierarchyInput("10", "Legacy Cat", None, None),
        # Confirmed root
        CategoryHierarchyInput("100", "Informática", None, _SYNCED_AT),
        # Child & grandchild
        CategoryHierarchyInput("101", "Componentes", "100", _SYNCED_AT),
        CategoryHierarchyInput("102", "Discos duros", "101", _SYNCED_AT),
        # Missing parent (unresolved)
        CategoryHierarchyInput("200", "Orphan Child", "999", _SYNCED_AT),
        # Parent exists in DB from product sync, but parent itself has unknown hierarchy
        CategoryHierarchyInput("201", "Child Of Legacy", "10", _SYNCED_AT),
        # Self-parent
        CategoryHierarchyInput("300", "Self Loop", "300", _SYNCED_AT),
        # Two-node cycle
        CategoryHierarchyInput("400", "Cycle A", "401", _SYNCED_AT),
        CategoryHierarchyInput("401", "Cycle B", "400", _SYNCED_AT),
    ]

    resolved = resolve_category_hierarchy(rows)

    assert resolved["10"].hierarchy_status == "unknown"
    assert resolved["10"].hierarchy_path is None
    assert resolved["10"].depth is None

    assert resolved["100"].hierarchy_status == "root"
    assert resolved["100"].hierarchy_path == "Informática"
    assert resolved["100"].depth == 0
    assert resolved["100"].parent_external_category_id is None

    assert resolved["101"].hierarchy_status == "resolved"
    assert resolved["101"].hierarchy_path == "Informática > Componentes"
    assert resolved["101"].depth == 1
    assert resolved["101"].parent_external_category_id == "100"

    assert resolved["102"].hierarchy_status == "resolved"
    assert resolved["102"].hierarchy_path == "Informática > Componentes > Discos duros"
    assert resolved["102"].depth == 2

    assert resolved["200"].hierarchy_status == "unresolved_parent"
    assert resolved["200"].hierarchy_path is None
    assert resolved["200"].parent_external_category_id == "999"

    assert resolved["201"].hierarchy_status == "unresolved_parent"
    assert resolved["201"].hierarchy_path is None

    assert resolved["300"].hierarchy_status == "self_parent"
    assert resolved["300"].hierarchy_path is None

    assert resolved["400"].hierarchy_status == "cycle_detected"
    assert resolved["400"].hierarchy_path is None
    assert resolved["401"].hierarchy_status == "cycle_detected"
    assert resolved["401"].hierarchy_path is None


def test_normalize_woocommerce_category_handles_root_parent_and_language_filter() -> None:
    root, reason = normalize_woocommerce_category(
        {"id": 60, "name": "TPV", "slug": "tpv-es", "parent": 0, "lang": "es"},
        expected_language="es",
    )
    assert reason is None
    assert root is not None
    assert root.external_category_id == "60"
    assert root.parent_external_category_id is None

    child, reason2 = normalize_woocommerce_category(
        {"id": 61, "name": "Impresoras", "slug": "impresoras-tpv", "parent": 60, "lang": "es"},
        expected_language="es",
    )
    assert reason2 is None
    assert child is not None
    assert child.parent_external_category_id == "60"

    skipped, skip_reason = normalize_woocommerce_category(
        {"id": 62, "name": "Printers", "slug": "printers-en", "parent": 0, "lang": "en"},
        expected_language="es",
    )
    assert skipped is None
    assert skip_reason == "non_target_language:en"


@pytest.mark.asyncio
async def test_httpx_client_category_fields_and_tax_settings_probe() -> None:
    captured_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        if request.url.path == "/wp-json/wc/v3/products/categories":
            return httpx.Response(
                200,
                json=[{"id": 60, "name": "TPV", "slug": "tpv-es", "parent": 0, "lang": "es"}],
                headers={"X-WP-Total": "1", "X-WP-TotalPages": "1"},
            )
        if request.url.path == "/wp-json/wc/v3/settings/tax":
            return httpx.Response(
                200,
                json=[
                    {"id": "woocommerce_prices_include_tax", "value": "no"},
                    {"id": "woocommerce_tax_display_shop", "value": "incl"},
                ],
            )
        if request.url.path == "/wp-json/wc/v3/settings/general/woocommerce_calc_taxes":
            return httpx.Response(200, json={"id": "woocommerce_calc_taxes", "value": "yes"})
        return httpx.Response(404)

    cfg = WooCommerceSourceConfig(
        source_code="zoca_woocommerce",
        source_name="Zoca",
        base_url="https://example.test",
        consumer_key="ck",
        consumer_secret="cs",
    )
    client = HttpxWooCommerceClient(cfg, transport=httpx.MockTransport(handler))

    page = await client.fetch_categories_page(page=1, per_page=100, language="es")
    assert page.total == 1
    assert page.total_pages == 1
    assert len(page.items) == 1
    cat_req = captured_requests[0]
    assert cat_req.url.params.get("_fields") == ",".join(DEFAULT_CATEGORY_SYNC_FIELDS)
    assert cat_req.url.params.get("lang") == "es"
    assert cat_req.url.params.get("wpml_language") == "es"

    probe = await client.fetch_price_tax_basis()
    assert probe.accessible is True
    assert probe.price_tax_basis == "tax_exclusive"
    assert probe.provenance is not None
    assert "woocommerce_prices_include_tax=no" in probe.provenance


@pytest.mark.asyncio
async def test_httpx_client_tax_probe_handles_forbidden_gracefully() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"code": "woocommerce_rest_cannot_view"})

    cfg = WooCommerceSourceConfig(
        source_code="zoca_woocommerce",
        source_name="Zoca",
        base_url="https://example.test",
        consumer_key="ck",
        consumer_secret="cs",
    )
    client = HttpxWooCommerceClient(cfg, transport=httpx.MockTransport(handler))
    probe = await client.fetch_price_tax_basis()
    assert probe.accessible is False
    assert probe.price_tax_basis == "unspecified"
    assert probe.provenance is not None and "HTTP 403" in probe.provenance


class _FakeMetaRepo(SourceMetadataRepository):
    def __init__(self) -> None:
        self.tax_calls: list[tuple[str, PriceTaxBasis, str | None, bool]] = []

    async def upsert_source_categories_hierarchy(
        self,
        source_code: str,
        categories: object,
        *,
        dry_run: bool = False,
        synced_at: datetime | None = None,
        fence: object | None = None,
    ) -> CategoryHierarchyUpsertOutcome:
        cats = cast(tuple[NormalizedCategoryMetadata, ...], categories)
        stamp = synced_at or _SYNCED_AT
        return CategoryHierarchyUpsertOutcome(
            created_count=len(cats),
            updated_count=0,
            unchanged_count=0,
            all_source_categories=tuple(
                CategoryHierarchyInput(
                    external_category_id=c.external_category_id,
                    name=c.name,
                    parent_external_category_id=c.parent_external_category_id,
                    hierarchy_synced_at=stamp,
                )
                for c in cats
            ),
            referenced_external_category_ids=frozenset({"60", "999"}),
        )

    async def update_source_price_tax_basis(
        self,
        source_code: str,
        *,
        price_tax_basis: PriceTaxBasis,
        provenance: str | None,
        verified_at: datetime | None,
        dry_run: bool = False,
        allow_verified_flip: bool = False,
        fence: object | None = None,
    ) -> PriceTaxBasisUpdateOutcome:
        self.tax_calls.append((source_code, price_tax_basis, provenance, dry_run))
        return PriceTaxBasisUpdateOutcome(
            changed=True,
            preserved_existing=False,
            previous_basis="unspecified",
            effective_basis=price_tax_basis,
            effective_provenance=provenance,
        )


class _FakeMetaClient(WooCommerceMetadataClient):
    async def fetch_categories_page(
        self, *, page: int, per_page: int, language: str
    ) -> WooCommercePage:
        return WooCommercePage(
            page=page,
            items=[{"id": 60, "name": "TPV", "slug": "tpv-es", "parent": 0, "lang": "es"}],
            total=1,
            total_pages=1,
        )

    async def fetch_price_tax_basis(self) -> WooCommerceTaxSettingsProbe:
        return WooCommerceTaxSettingsProbe(
            price_tax_basis="unspecified",
            provenance="woocommerce_rest:settings/tax unavailable (HTTP 403)",
            accessible=False,
        )


@pytest.mark.asyncio
async def test_metadata_sync_service_uses_explicit_config_fallback_only_when_api_unavailable() -> (
    None
):
    repo = _FakeMetaRepo()
    client = _FakeMetaClient()
    service = WooCommerceMetadataSyncService(repo, client)
    cfg = WooCommerceSourceConfig(
        source_code="zoca_woocommerce",
        source_name="Zoca",
        base_url="https://example.test",
        consumer_key="ck",
        consumer_secret="cs",
    )

    report = await service.sync_metadata(
        cfg,
        dry_run=True,
        explicit_price_tax_basis="tax_inclusive",
        explicit_price_tax_basis_provenance="explicit_config:WOO_ZOCA_PRICE_TAX_BASIS",
    )
    assert report.dry_run is True
    assert report.pagination_complete is True
    assert report.root_count == 1
    assert report.missing_referenced_category_ids == ("999",)
    assert report.price_tax_basis == "tax_inclusive"
    assert report.price_tax_basis_provenance == "explicit_config:WOO_ZOCA_PRICE_TAX_BASIS"
    assert repo.tax_calls == [
        ("zoca_woocommerce", "tax_inclusive", "explicit_config:WOO_ZOCA_PRICE_TAX_BASIS", True)
    ]
