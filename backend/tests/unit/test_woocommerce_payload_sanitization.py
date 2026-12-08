import json
from datetime import UTC, datetime
from typing import cast

import httpx
import pytest

from product_intelligence.domain.woocommerce import (
    WOOCOMMERCE_RAW_PAYLOAD_ALLOWED_KEYS,
    WooCommerceSourceConfig,
    normalize_woocommerce_simple_product,
    sanitize_woocommerce_raw_payload,
)
from product_intelligence.infrastructure.woocommerce.client import (
    DEFAULT_PRODUCT_SYNC_FIELDS,
    HttpxWooCommerceClient,
)


def _sample_full_woo_payload() -> dict[str, object]:
    return {
        "id": 239757,
        "name": "Portatil Test",
        "slug": "portatil-test-es-14458",
        "permalink": "https://example.test/producto/portatil-test-es-14458/",
        "type": "simple",
        "status": "publish",
        "lang": "es",
        "translations": {"es": "239757", "fr": "239814", "pt-pt": 239915},
        "sku": "TEST-SKU-01",
        "price": "299.00",
        "regular_price": "349.00",
        "sale_price": "299.00",
        "stock_status": "instock",
        "stock_quantity": 5,
        "manage_stock": True,
        "catalog_visibility": "visible",
        "description": "<p>Very long HTML description</p>",
        "short_description": "<p>Short HTML</p>",
        "date_modified_gmt": "2026-11-28T10:00:00",
        "categories": [
            {"id": 42, "name": "Portatiles", "slug": "portatiles", "extra_cat_field": "drop_me"}
        ],
        "images": [
            {
                "id": 9001,
                "src": "https://example.test/wp-content/uploads/main.jpg",
                "thumbnail": "https://example.test/wp-content/uploads/main-300x300.jpg",
                "srcset": "https://example.test/wp-content/uploads/main-300x300.jpg 300w",
                "alt": "Main Alt",
                "date_created": "2026-01-01T00:00:00",
                "name": "drop_image_name",
            },
            {
                "id": 9002,
                "src": "https://example.test/wp-content/uploads/gallery2.jpg",
            },
        ],
        "meta_data": [
            {"id": 1, "key": "dcatalogo_id", "value": "14458"},
            {"id": 2, "key": "mpn", "value": "MPN-999"},
            {"id": 3, "key": "gtin", "value": "8400000000011"},
            {"id": 4, "key": "customer_prices", "value": {"vip_client": "199.99"}},
            {"id": 5, "key": "customer_hidden", "value": ["secret_group"]},
            {"id": 6, "key": "dc_comments", "value": "CONFIDENTIAL_INTERNAL_NOTE"},
        ],
        "_links": {"self": [{"href": "https://example.test/wp-json/wc/v3/products/239757"}]},
        "yoast_head": "<meta name='secret'>",
        "unknown_top_level": {"nested": "should_be_dropped"},
    }


def test_normalize_extracts_structured_fields_before_sanitizing_raw_payload() -> None:
    raw = _sample_full_woo_payload()
    product, skip, reject = normalize_woocommerce_simple_product(raw, currency="EUR")
    assert skip is None
    assert reject is None
    assert product is not None

    # Required structured fields extracted BEFORE meta_data & HTML are stripped from raw_payload
    assert product.external_id == "239757"
    assert product.sku == "TEST-SKU-01"
    assert product.dcatalogo_id == "14458"
    assert product.mpn == "MPN-999"
    assert product.gtin == "8400000000011"
    assert product.description == "<p>Very long HTML description</p>"
    assert product.primary_image_url == "https://example.test/wp-content/uploads/main.jpg"
    assert (
        product.primary_thumbnail_url == "https://example.test/wp-content/uploads/main-300x300.jpg"
    )
    assert len(product.categories) == 1
    assert product.categories[0].external_category_id == "42"

    # Residual raw_payload strictly obeys explicit allowlist
    assert set(product.raw_payload.keys()).issubset(WOOCOMMERCE_RAW_PAYLOAD_ALLOWED_KEYS)
    assert "meta_data" not in product.raw_payload
    assert "_links" not in product.raw_payload
    assert "description" not in product.raw_payload
    assert "yoast_head" not in product.raw_payload
    assert "unknown_top_level" not in product.raw_payload

    serialized = json.dumps(product.raw_payload)
    assert "customer_prices" not in serialized
    assert "vip_client" not in serialized
    assert "customer_hidden" not in serialized
    assert "CONFIDENTIAL_INTERNAL_NOTE" not in serialized

    # Required WPML translations, primary image (without gallery2 or extra keys), & categories kept
    assert product.raw_payload["translations"] == {
        "es": "239757",
        "fr": "239814",
        "pt-pt": "239915",
    }
    images = product.raw_payload["images"]
    assert isinstance(images, list)
    images_list = cast(list[dict[str, object]], images)
    assert len(images_list) == 1
    assert set(images_list[0].keys()) == {"id", "src", "thumbnail", "srcset", "alt"}
    cats = product.raw_payload["categories"]
    assert cats == [{"id": 42, "name": "Portatiles", "slug": "portatiles"}]

    # Idempotency
    assert sanitize_woocommerce_raw_payload(product.raw_payload) == product.raw_payload


def test_sanitizer_handles_missing_and_malformed_optional_fields() -> None:
    assert sanitize_woocommerce_raw_payload(None) == {}
    assert sanitize_woocommerce_raw_payload({}) == {}
    malformed: dict[str, object] = {
        "id": True,  # bool rejected as scalar
        "slug": "   ",
        "translations": ["not-a-dict"],
        "images": ["not-a-dict"],
        "categories": "not-a-list",
        "meta_data": "corrupt",
    }
    assert sanitize_woocommerce_raw_payload(malformed) == {}


@pytest.mark.asyncio
async def test_woo_client_fetch_products_page_sends_explicit_fields_allowlist() -> None:
    captured_params: dict[str, str] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        for k, v in request.url.params.items():
            captured_params[k] = v
        return httpx.Response(
            200,
            json=[],
            headers={"X-WP-Total": "0", "X-WP-TotalPages": "1"},
        )

    cfg = WooCommerceSourceConfig(
        source_code="test_woo",
        source_name="Test Woo",
        base_url="https://example.test",
        consumer_key="ck_test",
        consumer_secret="cs_test",
    )
    client = HttpxWooCommerceClient(cfg, transport=httpx.MockTransport(_handler))
    await client.fetch_products_page(page=1, per_page=50, product_type="simple", language="es")

    assert "_fields" in captured_params
    fields = tuple(captured_params["_fields"].split(","))
    assert fields == DEFAULT_PRODUCT_SYNC_FIELDS
    assert "_links" not in fields
    assert "yoast_head" not in fields
    assert "related_ids" not in fields
    assert "translations" in fields
    assert "meta_data" in fields

    # Verify incremental modified_after and pagination remain intact alongside _fields
    await client.fetch_products_page(
        page=2,
        per_page=25,
        product_type="simple",
        language="es",
        modified_after=datetime(2026, 11, 20, 10, 30, 0, tzinfo=UTC),
    )
    assert captured_params["page"] == "2"
    assert captured_params["per_page"] == "25"
    assert captured_params["modified_after"] == "2026-11-20T10:30:00"
    assert captured_params["_fields"] == ",".join(DEFAULT_PRODUCT_SYNC_FIELDS)


def test_projected_sync_fields_normalize_identically_to_full_woocommerce_payload() -> None:
    full_raw = _sample_full_woo_payload()
    projected_raw = {k: v for k, v in full_raw.items() if k in DEFAULT_PRODUCT_SYNC_FIELDS}

    full_norm, full_skip, full_reject = normalize_woocommerce_simple_product(
        full_raw, currency="EUR"
    )
    proj_norm, proj_skip, proj_reject = normalize_woocommerce_simple_product(
        projected_raw, currency="EUR"
    )
    assert full_skip is None and proj_skip is None
    assert full_reject is None and proj_reject is None
    assert full_norm is not None and proj_norm is not None
    assert proj_norm == full_norm
    assert proj_norm.content_hash == full_norm.content_hash
    assert proj_norm.raw_payload == full_norm.raw_payload
