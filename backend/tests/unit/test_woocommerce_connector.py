import json
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from product_intelligence.domain.woocommerce import (
    WooCommerceSourceConfig,
    WooCommerceTransportError,
    extract_language_from_product,
    normalize_woocommerce_simple_product,
)
from product_intelligence.infrastructure.woocommerce.client import HttpxWooCommerceClient

FIXTURES_DIR = Path(__file__).resolve().parents[3] / "docs" / "integrations" / "fixtures"


def _make_config() -> WooCommerceSourceConfig:
    return WooCommerceSourceConfig(
        source_code="zoca_woocommerce",
        source_name="Zoca WooCommerce (B2C)",
        base_url="https://zoca.example.test",
        consumer_key="ck_super_secret_key_value",
        consumer_secret="cs_super_secret_value",
        per_page=2,
        timeout_seconds=5.0,
        max_retries=2,
    )


def test_credential_redaction_in_config_repr() -> None:
    cfg = _make_config()
    rendered = repr(cfg)
    assert "ck_super_secret_key_value" not in rendered
    assert "cs_super_secret_value" not in rendered
    assert "***" in rendered


def test_normalize_sanitized_zoca_and_digalco_fixtures() -> None:
    zoca_samples = json.loads((FIXTURES_DIR / "zoca_product_samples.json").read_text("utf-8"))
    digalco_samples = json.loads((FIXTURES_DIR / "digalco_product_samples.json").read_text("utf-8"))

    # Zoca sample 0: Spanish simple product
    p0, skip0, rej0 = normalize_woocommerce_simple_product(
        zoca_samples[0], currency="EUR", expected_language="es"
    )
    assert skip0 is None and rej0 is None and p0 is not None
    assert p0.external_id == "90101"
    assert p0.sku == "SYN-DOCK-1001"
    assert p0.mpn == "MPN-DOCK-1001"
    assert p0.dcatalogo_id == "DCAT-1001"
    assert p0.price_amount == Decimal("40.00")
    assert p0.regular_price_amount == Decimal("40.00")
    assert p0.sale_price_amount is None
    assert p0.stock_quantity == 50
    assert p0.manage_stock is True
    assert p0.language_code == "es"
    assert p0.virtual is False
    assert p0.downloadable is False
    assert p0.attributes is not None and len(p0.attributes) == 1

    # Zoca sample 1: English translation (/en/) -> skipped
    p1, skip1, rej1 = normalize_woocommerce_simple_product(
        zoca_samples[1], currency="EUR", expected_language="es"
    )
    assert p1 is None and rej1 is None
    assert skip1 == "non_target_language:en"

    # Zoca sample 2: bundle -> skipped
    p2, skip2, rej2 = normalize_woocommerce_simple_product(
        zoca_samples[2], currency="EUR", expected_language="es"
    )
    assert p2 is None and rej2 is None
    assert skip2 == "unsupported_type:bundle"

    # Digalco sample 1: missing SKU edge case in /en/ -> skipped as non-es,
    # and if permalink were ES, missing SKU is preserved as None
    assert extract_language_from_product(digalco_samples[1]) == "en"
    es_missing_sku = dict(digalco_samples[1])
    es_missing_sku["permalink"] = "https://digalco.example.test/tienda/sample-desktop/"
    d1, skip_d1, rej_d1 = normalize_woocommerce_simple_product(
        es_missing_sku, currency="EUR", expected_language="es"
    )
    assert skip_d1 is None and rej_d1 is None and d1 is not None
    assert d1.sku is None
    assert d1.external_id == "95102"
    assert d1.dcatalogo_id == "DCAT-2002"


@pytest.mark.parametrize("bad_type", ["variable", "variation", "grouped", "external", "bundle"])
def test_unsupported_product_types_are_skipped(bad_type: str) -> None:
    raw: dict[str, object] = {
        "id": 500,
        "name": "Unsupported Item",
        "type": bad_type,
        "status": "publish",
        "permalink": "https://zoca.example.test/producto/unsupported/",
    }
    product, skip_reason, reject_reason = normalize_woocommerce_simple_product(
        raw, currency="EUR", expected_language="es"
    )
    assert product is None
    assert reject_reason is None
    assert skip_reason == f"unsupported_type:{bad_type}"


def test_virtual_downloadable_and_optional_identifiers() -> None:
    raw: dict[str, object] = {
        "id": 777,
        "name": "Digital License",
        "type": "simple",
        "status": "publish",
        "catalog_visibility": "catalog",
        "sku": "LIC-777",
        "global_unique_id": "0123456789012",
        "price": "19.9900",
        "regular_price": "24.9900",
        "sale_price": "19.9900",
        "stock_status": "instock",
        "stock_quantity": None,
        "manage_stock": False,
        "virtual": True,
        "downloadable": True,
        "permalink": "https://zoca.example.test/producto/digital-license/",
        "meta_data": [
            {"key": "mpn", "value": "MPN-777"},
            {"key": "dcatalogo_id", "value": "DCAT-777"},
        ],
    }
    product, skip, reject = normalize_woocommerce_simple_product(
        raw, currency="EUR", expected_language="es"
    )
    assert skip is None and reject is None and product is not None
    assert product.virtual is True
    assert product.downloadable is True
    assert product.gtin == "0123456789012"
    assert product.mpn == "MPN-777"
    assert product.dcatalogo_id == "DCAT-777"
    assert product.price_amount == Decimal("19.99")
    assert product.regular_price_amount == Decimal("24.99")
    assert product.sale_price_amount == Decimal("19.99")
    assert product.catalog_visibility == "catalog"


async def test_httpx_client_handles_missing_headers_and_retries() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        assert request.method == "GET"
        assert request.url.params["type"] == "simple"
        assert request.url.params["wpml_language"] == "es"
        if attempts == 1:
            return httpx.Response(503, json={"message": "temporarily unavailable"})
        # Second attempt succeeds without X-WP-Total / X-WP-TotalPages headers
        return httpx.Response(200, json=[{"id": 1, "name": "Ok", "type": "simple"}])

    cfg = _make_config()
    client = HttpxWooCommerceClient(cfg, transport=httpx.MockTransport(handler))
    page = await client.fetch_products_page(
        page=1, per_page=2, product_type="simple", language="es"
    )
    assert attempts == 2
    assert len(page.items) == 1
    assert page.total is None
    assert page.total_pages is None


async def test_httpx_client_redacts_secrets_on_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"code": "woocommerce_rest_cannot_view"})

    cfg = _make_config()
    client = HttpxWooCommerceClient(cfg, transport=httpx.MockTransport(handler))
    with pytest.raises(WooCommerceTransportError) as exc_info:
        await client.fetch_products_page(page=1, per_page=2, product_type="simple", language="es")
    msg = str(exc_info.value)
    assert "401" in msg
    assert cfg.consumer_key not in msg
    assert cfg.consumer_secret not in msg


async def test_httpx_client_retries_timeout_and_raises_after_exhaustion() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("timed out", request=request)

    cfg = _make_config()
    client = HttpxWooCommerceClient(cfg, transport=httpx.MockTransport(handler))
    with pytest.raises(WooCommerceTransportError, match="ReadTimeout"):
        await client.fetch_products_page(page=1, per_page=2, product_type="simple", language="es")
    assert attempts == cfg.max_retries


async def test_woo_sync_preserves_canonical_and_local_hosts() -> None:
    from collections.abc import Sequence
    from datetime import datetime

    from product_intelligence.application.woocommerce_sync import WooCommerceSyncService
    from product_intelligence.domain.products import (
        IngestionSummary,
        NormalizedProductInput,
        ProductIngestionRepository,
        SourceDescriptor,
    )
    from product_intelligence.domain.woocommerce import WooCommercePage

    captured_sources: list[SourceDescriptor] = []

    class _FakeRepo(ProductIngestionRepository):
        async def import_batch(
            self,
            source: SourceDescriptor,
            fixture_name: str,
            products: Sequence[NormalizedProductInput],
            *,
            records_skipped: int = 0,
            complete_scope: tuple[str, str] | None = None,
            fence: object | None = None,
        ) -> IngestionSummary:
            captured_sources.append(source)
            return IngestionSummary(
                run_id=1,
                source_code=source.code,
                status="succeeded",
                records_total=len(products),
                records_created=len(products),
                records_updated=0,
                records_unchanged=0,
            )

    class _FakeClient:
        async def fetch_products_page(
            self,
            *,
            page: int,
            per_page: int,
            product_type: str,
            language: str,
            modified_after: datetime | None = None,
        ) -> WooCommercePage:
            if page > 1:
                return WooCommercePage(page=page, items=[], total=1, total_pages=1)
            return WooCommercePage(
                page=1,
                items=[
                    {
                        "id": 5952,
                        "sku": "HD320STA-72",
                        "name": "Disco duro",
                        "type": "simple",
                        "status": "publish",
                        "price": "19.00",
                        "stock_status": "instock",
                        "permalink": "https://digalco-local.ddev.site/tienda/hd320/",
                        "lang": "es",
                    }
                ],
                total=1,
                total_pages=1,
            )

    cfg = WooCommerceSourceConfig(
        source_code="digalco_woocommerce",
        source_name="Digalco WooCommerce (B2B)",
        base_url="https://digalco-local.ddev.site",
        consumer_key="ck_test",
        consumer_secret="cs_test",
        canonical_hosts=("digalco.com",),
        local_hosts=("digalco-local.ddev.site",),
    )
    service = WooCommerceSyncService(_FakeRepo(), _FakeClient())  # type: ignore[arg-type]
    await service.sync(cfg, mode="complete")
    assert len(captured_sources) == 1
    assert captured_sources[0].canonical_hosts == ("digalco.com",)
    assert captured_sources[0].local_hosts == ("digalco-local.ddev.site",)
