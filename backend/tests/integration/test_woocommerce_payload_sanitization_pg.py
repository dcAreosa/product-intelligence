import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from product_intelligence.domain.woocommerce import normalize_woocommerce_simple_product
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.localization_repository import (
    SqlAlchemyLocalizationSyncRepository,
)
from product_intelligence.infrastructure.db.models import (
    CanonicalProductModel,
    SourceProductModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.product_repository import (
    SqlAlchemyProductIngestionRepository,
)
from product_intelligence.infrastructure.db.session import DatabaseManager


async def _truncate_products(db_manager: DatabaseManager) -> None:
    async with db_manager.session_factory() as session, session.begin():
        await session.execute(
            text(
                """
                TRUNCATE TABLE
                    source_product_categories,
                    source_categories,
                    source_product_url_aliases,
                    source_product_identifier_history,
                    source_products,
                    canonical_products,
                    ingestion_runs,
                    source_systems
                RESTART IDENTITY CASCADE
                """
            )
        )


@pytest.mark.asyncio
async def test_woocommerce_payload_sanitation_dry_run_execute_idempotent_and_isolated() -> None:
    settings = get_settings()
    db_manager = DatabaseManager(settings.database_url)
    try:
        await _truncate_products(db_manager)
        fixed_ts = datetime(2026, 11, 15, 12, 0, 0, tzinfo=UTC)

        raw_dirty: dict[str, object] = {
            "id": 5001,
            "name": "Laptop Sanitize Test",
            "slug": "laptop-sanitize-test",
            "permalink": "https://store-a.test/producto/laptop-sanitize-test/",
            "type": "simple",
            "status": "publish",
            "lang": "es",
            "translations": {"es": "5001", "fr": "5002"},
            "sku": "SAN-SKU-1",
            "price": "399.00",
            "stock_status": "instock",
            "stock_quantity": 3,
            "description": "<p>Long HTML description</p>",
            "date_modified_gmt": "2026-11-15T12:00:00",
            "categories": [{"id": 10, "name": "Laptops", "slug": "laptops", "extra": "drop"}],
            "images": [
                {
                    "id": 801,
                    "src": "https://store-a.test/img/main.jpg",
                    "thumbnail": "https://store-a.test/img/main-300x300.jpg",
                    "alt": "Main",
                    "extra_img": "drop",
                },
                {"id": 802, "src": "https://store-a.test/img/second.jpg"},
            ],
            "meta_data": [
                {"id": 1, "key": "dcatalogo_id", "value": "9100"},
                {"id": 2, "key": "customer_prices", "value": {"b2b_vip": "SECRET_PRICE_123"}},
                {"id": 3, "key": "customer_hidden", "value": ["SECRET_GROUP_XYZ"]},
                {"id": 4, "key": "dc_comments", "value": "SECRET_COMMENT_999"},
            ],
            "_links": {"self": [{"href": "https://store-a.test/wp-json/wc/v3/products/5001"}]},
        }

        async with db_manager.session_factory() as session, session.begin():
            src_a = SourceSystemModel(
                code="woo_store_a",
                name="Woo Store A",
                source_type="woocommerce_rest",
                canonical_hosts=["store-a.test"],
                local_hosts=[],
            )
            src_b = SourceSystemModel(
                code="woo_store_b",
                name="Woo Store B",
                source_type="woocommerce_rest",
                canonical_hosts=["store-b.test"],
                local_hosts=[],
            )
            src_csv = SourceSystemModel(
                code="generic_csv",
                name="Generic CSV",
                source_type="fixture_json",
                canonical_hosts=[],
                local_hosts=[],
            )
            session.add_all([src_a, src_b, src_csv])
            await session.flush()

            cp_a = CanonicalProductModel(canonical_slug="cp-a-1", title="Laptop Sanitize Test")
            cp_b = CanonicalProductModel(canonical_slug="cp-b-1", title="Store B Product")
            session.add_all([cp_a, cp_b])
            await session.flush()

            sp_a = SourceProductModel(
                source_system_id=src_a.id,
                canonical_product_id=cp_a.id,
                external_id="5001",
                sku="SAN-SKU-1",
                dcatalogo_id="9100",
                language_code="es",
                title="Laptop Sanitize Test",
                description="<p>Long HTML description</p>",
                status="publish",
                product_type="simple",
                price_amount=Decimal("399.00"),
                currency="EUR",
                stock_status="instock",
                stock_quantity=3,
                permalink="https://store-a.test/producto/laptop-sanitize-test/",
                primary_image_url="https://store-a.test/img/main.jpg",
                primary_thumbnail_url="https://store-a.test/img/main-300x300.jpg",
                primary_image_alt="Main",
                primary_image_external_id="801",
                source_modified_at=fixed_ts,
                content_hash="fixed-hash-a",
                raw_payload=dict(raw_dirty),
                first_seen_at=fixed_ts,
                last_seen_at=fixed_ts,
            )
            sp_b = SourceProductModel(
                source_system_id=src_b.id,
                canonical_product_id=cp_b.id,
                external_id="6001",
                sku="STORE-B-1",
                language_code="es",
                title="Store B Product",
                status="publish",
                product_type="simple",
                price_amount=Decimal("100.00"),
                currency="EUR",
                stock_status="instock",
                content_hash="fixed-hash-b",
                raw_payload=dict(raw_dirty),
                first_seen_at=fixed_ts,
                last_seen_at=fixed_ts,
            )
            session.add_all([sp_a, sp_b])

        repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)

        # Reject unknown and non-WooCommerce sources
        with pytest.raises(LookupError):
            await repo.sanitize_woocommerce_raw_payloads(source_code="missing_store")
        with pytest.raises(ValueError, match="source_type"):
            await repo.sanitize_woocommerce_raw_payloads(source_code="generic_csv")

        # 1. Dry-run: zero mutations, accurate counts, zero secret values in report
        dry_report = await repo.sanitize_woocommerce_raw_payloads(
            source_code="woo_store_a",
            dry_run=True,
        )
        assert dry_report.dry_run is True
        assert dry_report.scanned_products == 1
        assert dry_report.eligible_products == 1
        assert dry_report.updated_products == 0
        assert dry_report.unchanged_products == 0
        assert dry_report.bytes_before > dry_report.bytes_after
        assert "customer_prices" in dry_report.removed_meta_key_counts
        assert "customer_hidden" in dry_report.removed_meta_key_counts
        assert "dc_comments" in dry_report.removed_meta_key_counts

        report_dump = json.dumps(
            {
                "removed_top": dry_report.removed_top_level_key_counts,
                "removed_meta": dry_report.removed_meta_key_counts,
            }
        )
        assert "SECRET_PRICE_123" not in report_dump
        assert "SECRET_GROUP_XYZ" not in report_dump
        assert "SECRET_COMMENT_999" not in report_dump

        # Verify DB untouched after dry-run
        async with db_manager.session_factory() as session:
            row_a = (
                await session.execute(
                    select(SourceProductModel).where(SourceProductModel.external_id == "5001")
                )
            ).scalar_one()
            assert "meta_data" in row_a.raw_payload

        # 2. Execute sanitation on woo_store_a ONLY
        exec_report = await repo.sanitize_woocommerce_raw_payloads(
            source_code="woo_store_a",
            dry_run=False,
        )
        assert exec_report.dry_run is False
        assert exec_report.scanned_products == 1
        assert exec_report.eligible_products == 1
        assert exec_report.updated_products == 1
        assert exec_report.unchanged_products == 0

        # Verify woo_store_a sanitized, structured columns unchanged, woo_store_b untouched
        async with db_manager.session_factory() as session:
            row_a = (
                await session.execute(
                    select(SourceProductModel).where(SourceProductModel.external_id == "5001")
                )
            ).scalar_one()
            row_b = (
                await session.execute(
                    select(SourceProductModel).where(SourceProductModel.external_id == "6001")
                )
            ).scalar_one()

            assert "meta_data" not in row_a.raw_payload
            assert "_links" not in row_a.raw_payload
            assert row_a.raw_payload["translations"] == {"es": "5001", "fr": "5002"}
            assert row_a.dcatalogo_id == "9100"
            assert row_a.sku == "SAN-SKU-1"
            assert row_a.price_amount == Decimal("399.00")
            assert row_a.content_hash == "fixed-hash-a"
            assert row_a.source_modified_at == fixed_ts
            assert row_a.last_seen_at == fixed_ts
            assert row_a.primary_thumbnail_url == "https://store-a.test/img/main-300x300.jpg"

            # Source isolation: woo_store_b was NOT touched
            assert "meta_data" in row_b.raw_payload

        # 3. Idempotent repeated execution
        second_report = await repo.sanitize_woocommerce_raw_payloads(
            source_code="woo_store_a",
            dry_run=False,
        )
        assert second_report.scanned_products == 1
        assert second_report.eligible_products == 0
        assert second_report.updated_products == 0
        assert second_report.unchanged_products == 1
        assert second_report.bytes_saved == 0

        # 4. Localization seeds & image backfill still work identically on sanitized raw_payload
        loc_repo = SqlAlchemyLocalizationSyncRepository(db_manager.session_factory)
        seeds = await loc_repo.list_primary_products_for_localization(
            source_code="woo_store_a",
            primary_language="es",
        )
        assert len(seeds) == 1
        assert seeds[0].translations_map == {"es": "5001", "fr": "5002"}

        img_report = await repo.backfill_product_images(source_code="woo_store_a", dry_run=True)
        assert img_report.eligible_count == 1
        assert img_report.missing_count == 0
        assert img_report.invalid_count == 0

        # 5. Normal import path produces identical sanitized payload
        normalized, skip, reject = normalize_woocommerce_simple_product(raw_dirty, currency="EUR")
        assert skip is None and reject is None and normalized is not None
        assert normalized.raw_payload == row_a.raw_payload
    finally:
        await db_manager.dispose()


@pytest.mark.asyncio
async def test_woocommerce_payload_sanitation_batch_failure_rolls_back_and_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failing second batch rolls back cleanly while preserving batch 1; retry finishes rest."""
    settings = get_settings()
    db_manager = DatabaseManager(settings.database_url)
    try:
        await _truncate_products(db_manager)
        dirty = {
            "id": 1,
            "slug": "p",
            "type": "simple",
            "status": "publish",
            "lang": "es",
            "translations": {"es": "1"},
            "meta_data": [{"key": "customer_prices", "value": "x"}],
        }
        async with db_manager.session_factory() as session, session.begin():
            src = SourceSystemModel(
                code="woo_retry",
                name="Woo Retry",
                source_type="woocommerce_rest",
                canonical_hosts=["retry.test"],
                local_hosts=[],
            )
            session.add(src)
            await session.flush()
            for idx in (1, 2):
                cp = CanonicalProductModel(canonical_slug=f"cp-r-{idx}", title=f"Prod {idx}")
                session.add(cp)
                await session.flush()
                session.add(
                    SourceProductModel(
                        source_system_id=src.id,
                        canonical_product_id=cp.id,
                        external_id=str(7000 + idx),
                        sku=f"RETRY-{idx}",
                        language_code="es",
                        title=f"Prod {idx}",
                        status="publish",
                        product_type="simple",
                        price_amount=Decimal("10.00"),
                        currency="EUR",
                        stock_status="instock",
                        content_hash=f"h-r-{idx}",
                        raw_payload=dict(dirty, id=7000 + idx),
                    )
                )

        repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
        from product_intelligence.infrastructure.db import product_repository as pr_mod

        real_sanitizer = pr_mod.sanitize_woocommerce_raw_payload
        calls = 0

        def _flaky_sanitizer(raw: object) -> dict[str, object]:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("Simulated mid-batch failure")
            return real_sanitizer(raw)  # type: ignore[arg-type]

        monkeypatch.setattr(pr_mod, "sanitize_woocommerce_raw_payload", _flaky_sanitizer)
        with pytest.raises(RuntimeError, match="Simulated mid-batch failure"):
            await repo.sanitize_woocommerce_raw_payloads(
                source_code="woo_retry",
                dry_run=False,
                batch_size=1,
            )

        # Batch 1 committed cleanly; batch 2 rolled back and still has meta_data
        async with db_manager.session_factory() as session:
            r1 = (
                await session.execute(
                    select(SourceProductModel).where(SourceProductModel.external_id == "7001")
                )
            ).scalar_one()
            r2 = (
                await session.execute(
                    select(SourceProductModel).where(SourceProductModel.external_id == "7002")
                )
            ).scalar_one()
            assert "meta_data" not in r1.raw_payload
            assert "meta_data" in r2.raw_payload

        # Restore sanitizer and re-run: only remaining record #2 is updated
        monkeypatch.setattr(pr_mod, "sanitize_woocommerce_raw_payload", real_sanitizer)
        retry_report = await repo.sanitize_woocommerce_raw_payloads(
            source_code="woo_retry",
            dry_run=False,
            batch_size=1,
        )
        assert retry_report.scanned_products == 2
        assert retry_report.unchanged_products == 1
        assert retry_report.eligible_products == 1
        assert retry_report.updated_products == 1
    finally:
        await db_manager.dispose()
