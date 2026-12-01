"""Unit tests for product primary image extraction, media URL normalization, and CSP validation."""

from __future__ import annotations

import subprocess
from decimal import Decimal
from pathlib import Path

import pytest

from product_intelligence.domain.products import (
    compute_product_content_hash,
    extract_primary_image_from_payload,
    media_identity_fingerprint,
    normalize_media_host,
    normalize_media_url,
)
from product_intelligence.domain.woocommerce import normalize_woocommerce_simple_product

REPO_ROOT = Path(__file__).resolve().parents[3]
CSP_VALIDATOR_SCRIPT = REPO_ROOT / "frontend" / "docker-entrypoint-validate-csp.sh"


class TestMediaHostValidation:
    def test_accepts_bare_host_and_optional_port(self) -> None:
        assert normalize_media_host("WWW.Zoca.ES") == "www.zoca.es"
        assert normalize_media_host("zoca-local.ddev.site:8443") == "zoca-local.ddev.site:8443"
        assert normalize_media_host("   ") is None
        assert normalize_media_host(None) is None

    @pytest.mark.parametrize(
        "bad_host",
        [
            "https://www.zoca.es",
            "www.zoca.es/uploads",
            "*.zoca.es",
            "user@www.zoca.es",
            "www.zoca.es;img-src",
            "www.zoca.es:99999",
            "www.zoca.es:0",
            "bad host.es",
        ],
    )
    def test_rejects_invalid_media_hosts(self, bad_host: str) -> None:
        with pytest.raises(ValueError):
            normalize_media_host(bad_host)


class TestMediaUrlNormalization:
    def test_preserves_asset_case_and_query_without_trailing_slash(self) -> None:
        url = "https://digalco.com/wp-content/uploads/Product_01/HP00610_Main.JPG?v=42"
        assert normalize_media_url(url) == url

    def test_rewrites_local_host_only_when_explicit_media_delivery_host_set(self) -> None:
        raw = "https://zoca-local.ddev.site/wp-content/uploads/images/product/1510/hp00326_01-324x243.jpg"
        # No override -> preserve local host access
        assert (
            normalize_media_url(
                raw,
                local_hosts=("zoca-local.ddev.site",),
                media_delivery_host=None,
            )
            == raw
        )
        # Explicit override -> rewrite configured local host to https://media_delivery_host
        assert (
            normalize_media_url(
                raw,
                local_hosts=("zoca-local.ddev.site",),
                media_delivery_host="www.zoca.es",
            )
            == "https://www.zoca.es/wp-content/uploads/images/product/1510/hp00326_01-324x243.jpg"
        )
        # Non-local host is never rewritten by media_delivery_host
        public = "https://digalco.com/wp-content/uploads/a.jpg"
        assert (
            normalize_media_url(
                public,
                local_hosts=("zoca-local.ddev.site",),
                media_delivery_host="www.zoca.es",
            )
            == public
        )

    @pytest.mark.parametrize(
        "unsafe_url",
        [
            "javascript:alert(1)",
            "data:image/svg+xml;base64,PHN2Zz4=",
            "http://public.example.com/a.jpg",
            "https://user:pass@digalco.com/a.jpg",
            "https://digalco.com/a.jpg#frag",
            "https://digalco.com/",
            "/etc/passwd",
            "/demo-media/../secret.svg",
            "https://digalco.com/a\n.jpg",
        ],
    )
    def test_rejects_unsafe_or_malformed_urls(self, unsafe_url: str) -> None:
        assert normalize_media_url(unsafe_url) is None

    def test_allows_offline_demo_media_relative_paths(self) -> None:
        assert normalize_media_url("/demo-media/laptop-thumb.svg") == "/demo-media/laptop-thumb.svg"


class TestPrimaryImageExtractionAndThumbnailPolicy:
    def test_prefers_explicit_thumbnail_and_rewrites_local_host(self) -> None:
        payload: dict[str, object] = {
            "images": [
                {
                    "id": 59428,
                    "src": "https://zoca-local.ddev.site/wp-content/uploads/hp00326_01.jpg",
                    "thumbnail": "https://zoca-local.ddev.site/wp-content/uploads/hp00326_01-324x243.jpg",
                    "srcset": (
                        "https://zoca-local.ddev.site/wp-content/uploads/hp00326_01.jpg 800w, "
                        "https://zoca-local.ddev.site/wp-content/uploads/"
                        "hp00326_01-300x225.jpg 300w"
                    ),
                    "alt": "  HP Laptop  ",
                }
            ]
        }
        img, status = extract_primary_image_from_payload(
            payload,
            local_hosts=("zoca-local.ddev.site",),
            media_delivery_host="www.zoca.es",
        )
        assert status == "populated"
        assert img.image_url == "https://www.zoca.es/wp-content/uploads/hp00326_01.jpg"
        assert img.thumbnail_url == "https://www.zoca.es/wp-content/uploads/hp00326_01-324x243.jpg"
        assert img.alt == "HP Laptop"
        assert img.external_id == "59428"

    def test_selects_largest_srcset_candidate_at_most_450w_when_thumbnail_missing(self) -> None:
        payload: dict[str, object] = {
            "images": [
                {
                    "id": 101,
                    "src": "https://digalco.com/wp-content/uploads/item.jpg",
                    "srcset": (
                        "https://digalco.com/wp-content/uploads/item.jpg 800w, "
                        "https://digalco.com/wp-content/uploads/item-300x225.jpg 300w, "
                        "https://digalco.com/wp-content/uploads/item-416x312.jpg 416w, "
                        "https://digalco.com/wp-content/uploads/item-768x576.jpg 768w"
                    ),
                }
            ]
        }
        img, status = extract_primary_image_from_payload(payload)
        assert status == "populated"
        assert img.image_url == "https://digalco.com/wp-content/uploads/item.jpg"
        assert img.thumbnail_url == "https://digalco.com/wp-content/uploads/item-416x312.jpg"

    def test_never_falls_back_to_full_resolution_src_for_thumbnail(self) -> None:
        payload: dict[str, object] = {
            "images": [
                {
                    "id": 102,
                    "src": "https://digalco.com/wp-content/uploads/large-only.jpg",
                    "srcset": (
                        "https://digalco.com/wp-content/uploads/large-only.jpg 800w, "
                        "https://digalco.com/wp-content/uploads/large-768.jpg 768w"
                    ),
                }
            ]
        }
        img, status = extract_primary_image_from_payload(payload)
        assert status == "populated"
        assert img.image_url == "https://digalco.com/wp-content/uploads/large-only.jpg"
        assert img.thumbnail_url is None

    def test_missing_and_invalid_statuses(self) -> None:
        img_missing, status_missing = extract_primary_image_from_payload({"images": []})
        assert status_missing == "missing"
        assert img_missing.image_url is None and img_missing.thumbnail_url is None

        img_invalid, status_invalid = extract_primary_image_from_payload(
            {"images": [{"src": "javascript:alert(1)", "thumbnail": "http://bad.example/a.jpg"}]}
        )
        assert status_invalid == "invalid"
        assert img_invalid.image_url is None and img_invalid.thumbnail_url is None


class TestContentHashMediaHostIndependence:
    def test_media_delivery_host_change_does_not_change_content_hash(self) -> None:
        raw: dict[str, object] = {
            "id": 12021,
            "name": "HP EliteBook",
            "type": "simple",
            "status": "publish",
            "sku": "HP00326",
            "price": "299.00",
            "stock_status": "instock",
            "permalink": "https://zoca-local.ddev.site/producto/hp-elitebook/",
            "images": [
                {
                    "id": 59428,
                    "src": "https://zoca-local.ddev.site/wp-content/uploads/hp00326_01.jpg",
                    "thumbnail": "https://zoca-local.ddev.site/wp-content/uploads/hp00326_01-324x243.jpg",
                    "alt": "",
                }
            ],
        }
        p_local, _, _ = normalize_woocommerce_simple_product(
            raw,
            currency="EUR",
            local_hosts=("zoca-local.ddev.site",),
            media_delivery_host=None,
        )
        p_public, _, _ = normalize_woocommerce_simple_product(
            raw,
            currency="EUR",
            local_hosts=("zoca-local.ddev.site",),
            media_delivery_host="www.zoca.es",
        )
        assert p_local is not None and p_public is not None
        assert p_local.primary_thumbnail_url != p_public.primary_thumbnail_url
        assert p_local.content_hash == p_public.content_hash
        assert (
            media_identity_fingerprint(
                p_local.primary_image_url,
                local_hosts=("zoca-local.ddev.site",),
                media_delivery_host="www.zoca.es",
            )
            == "<delivery-host>/wp-content/uploads/hp00326_01.jpg"
        )
        # Genuine upstream non-local origin changes are preserved and distinct
        fp_cdn_a = media_identity_fingerprint(
            "https://cdn-a.example/uploads/hp00326_01.jpg",
            local_hosts=("zoca-local.ddev.site",),
            media_delivery_host="zoca.es",
        )
        fp_cdn_b = media_identity_fingerprint(
            "https://cdn-b.example/uploads/hp00326_01.jpg",
            local_hosts=("zoca-local.ddev.site",),
            media_delivery_host="zoca.es",
        )
        assert fp_cdn_a != fp_cdn_b
        assert fp_cdn_a == "cdn-a.example/uploads/hp00326_01.jpg"

    def test_image_replacement_and_removal_change_content_hash(self) -> None:
        def _hash(
            *,
            primary_image_url: str | None = None,
            primary_thumbnail_url: str | None = None,
            primary_image_external_id: str | None = None,
        ) -> str:
            return compute_product_content_hash(
                sku="SKU-1",
                title="Test Item",
                status="publish",
                product_type="simple",
                price_amount=Decimal("99.00"),
                currency="EUR",
                stock_status="instock",
                category_name="Laptops",
                permalink="https://example.test/p/1/",
                primary_image_url=primary_image_url,
                primary_thumbnail_url=primary_thumbnail_url,
                primary_image_external_id=primary_image_external_id,
            )

        h_none = _hash()
        h_img1 = _hash(
            primary_image_url="https://digalco.com/wp-content/uploads/a.jpg",
            primary_thumbnail_url="https://digalco.com/wp-content/uploads/a-300x225.jpg",
            primary_image_external_id="1",
        )
        h_img2 = _hash(
            primary_image_url="https://digalco.com/wp-content/uploads/b.jpg",
            primary_thumbnail_url="https://digalco.com/wp-content/uploads/a-300x225.jpg",
            primary_image_external_id="2",
        )
        h_thumb2 = _hash(
            primary_image_url="https://digalco.com/wp-content/uploads/a.jpg",
            primary_thumbnail_url="https://digalco.com/wp-content/uploads/a-324x243.jpg",
            primary_image_external_id="1",
        )
        assert h_none != h_img1
        assert h_img1 != h_img2
        assert h_img1 != h_thumb2


class TestNginxCspOriginValidationScript:
    def _run_validator(self, value: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["sh", str(CSP_VALIDATOR_SCRIPT)],
            env={"FRONTEND_CSP_IMG_ORIGINS": value, "PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            check=False,
        )

    @pytest.mark.parametrize(
        "valid_value",
        [
            "",
            "   ",
            "https://www.zoca.es",
            "https://www.zoca.es https://digalco.com",
            "https://media.example.org:8443",
        ],
    )
    def test_accepts_empty_and_explicit_https_origins(self, valid_value: str) -> None:
        res = self._run_validator(valid_value)
        assert res.returncode == 0, res.stderr

    @pytest.mark.parametrize(
        "invalid_value",
        [
            "https:",
            "https://*",
            "https://*.zoca.es",
            "http://digalco.com",
            "https://digalco.com/uploads",
            "https://digalco.com; script-src 'unsafe-inline'",
            "'unsafe-inline'",
        ],
    )
    def test_rejects_wildcards_non_https_and_injection(self, invalid_value: str) -> None:
        res = self._run_validator(invalid_value)
        assert res.returncode != 0
