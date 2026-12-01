"""Offline deterministic synthetic multi-store demonstration data seeder."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from product_intelligence.domain.ads import (
    ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
    ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
    compute_ads_campaign_content_hash,
    compute_ads_product_content_hash,
    normalize_ads_feed_label,
    normalize_ads_product_language,
    normalize_ads_sku,
)
from product_intelligence.domain.analytics import (
    ACTIVE_GA4_REPORT_DEFINITION,
    compute_ga4_fact_content_hash,
)
from product_intelligence.domain.gsc import (
    ACTIVE_GSC_REPORT_DEFINITION,
    GSC_SEARCH_TYPE_WEB,
    compute_gsc_fact_content_hash,
)
from product_intelligence.domain.products import (
    ProductStatus,
    ProductType,
    StockStatus,
    compute_product_content_hash,
)
from product_intelligence.infrastructure.db.models import (
    AdsAccountModel,
    AdsCampaignDailyFactModel,
    AdsImportRunModel,
    AdsProductDailyFactModel,
    AnalyticsImportRunModel,
    AnalyticsPropertyModel,
    CanonicalProductModel,
    Ga4ItemDailyFactModel,
    GscImportRunModel,
    GscPageDailyFactModel,
    GscPropertyModel,
    IngestionRunModel,
    LocalizationSyncRunModel,
    MatchCandidateModel,
    ReconciliationDecisionModel,
    SourceCategoryModel,
    SourceProductCategoryModel,
    SourceProductIdentifierHistoryModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)

DEMO_STORE_EU_CODE = "demo_store_eu"
DEMO_STORE_US_CODE = "demo_store_us"
DEMO_SOURCE_CODES: tuple[str, ...] = (DEMO_STORE_EU_CODE, DEMO_STORE_US_CODE)

DEMO_GSC_CODES: tuple[str, ...] = ("demo-gsc-eu", "demo-gsc-us")
DEMO_GA4_CODES: tuple[str, ...] = (
    "demo-ga4-eu",
    "demo-ga4-eu-usd-legacy",
    "demo-ga4-us",
)
DEMO_ADS_CODES: tuple[str, ...] = ("demo-ads-eu", "demo-ads-us")
DEMO_ADS_CUSTOMER_IDS: tuple[str, ...] = ("9990001001", "9990002002")

DEMO_WINDOW_START = date(2026, 10, 19)
DEMO_WINDOW_END = date(2026, 11, 22)
DEMO_SEED_TIMESTAMP = datetime(2026, 11, 23, 9, 0, 0, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class DemoSeedSummary:
    """Summary of offline synthetic demonstration entities seeded."""

    sources: int
    products: int
    categories: int
    url_aliases: int
    identifier_history_rows: int
    match_candidates: int
    gsc_facts: int
    ga4_facts: int
    ads_campaign_facts: int
    ads_product_facts: int
    date_start: date
    date_end: date


async def _cleanup_demo_records(session: AsyncSession) -> None:
    """Remove only prior ``demo_*`` scoped rows while preserving non-demo catalogs."""
    demo_source_ids = list(
        await session.scalars(
            select(SourceSystemModel.id).where(SourceSystemModel.code.in_(DEMO_SOURCE_CODES))
        )
    )
    if demo_source_ids:
        demo_product_ids = list(
            await session.scalars(
                select(SourceProductModel.id).where(
                    SourceProductModel.source_system_id.in_(demo_source_ids)
                )
            )
        )
        demo_canonical_ids = list(
            await session.scalars(
                select(SourceProductModel.canonical_product_id).where(
                    SourceProductModel.source_system_id.in_(demo_source_ids)
                )
            )
        )
        if demo_product_ids:
            await session.execute(
                delete(ReconciliationDecisionModel).where(
                    ReconciliationDecisionModel.source_product_id.in_(demo_product_ids)
                )
            )
            await session.execute(
                delete(MatchCandidateModel).where(
                    or_(
                        MatchCandidateModel.left_source_product_id.in_(demo_product_ids),
                        MatchCandidateModel.right_source_product_id.in_(demo_product_ids),
                    )
                )
            )
            await session.execute(
                delete(SourceProductCategoryModel).where(
                    SourceProductCategoryModel.source_product_id.in_(demo_product_ids)
                )
            )
            await session.execute(
                delete(SourceProductUrlAliasModel).where(
                    SourceProductUrlAliasModel.source_product_id.in_(demo_product_ids)
                )
            )
            await session.execute(
                delete(SourceProductIdentifierHistoryModel).where(
                    SourceProductIdentifierHistoryModel.source_product_id.in_(demo_product_ids)
                )
            )
            await session.execute(
                delete(SourceProductModel).where(SourceProductModel.id.in_(demo_product_ids))
            )

        await session.execute(
            delete(SourceCategoryModel).where(
                SourceCategoryModel.source_system_id.in_(demo_source_ids)
            )
        )
        await session.execute(
            delete(LocalizationSyncRunModel).where(
                LocalizationSyncRunModel.source_system_id.in_(demo_source_ids)
            )
        )
        await session.execute(
            delete(IngestionRunModel).where(IngestionRunModel.source_system_id.in_(demo_source_ids))
        )
        await session.execute(
            delete(SourceSystemModel).where(SourceSystemModel.id.in_(demo_source_ids))
        )
        if demo_canonical_ids:
            await session.execute(
                delete(CanonicalProductModel).where(
                    CanonicalProductModel.id.in_(demo_canonical_ids),
                    CanonicalProductModel.canonical_slug.like("demo-%"),
                )
            )

    demo_gsc_ids = list(
        await session.scalars(
            select(GscPropertyModel.id).where(GscPropertyModel.property_code.in_(DEMO_GSC_CODES))
        )
    )
    if demo_gsc_ids:
        await session.execute(
            delete(GscPageDailyFactModel).where(
                GscPageDailyFactModel.gsc_property_id.in_(demo_gsc_ids)
            )
        )
        await session.execute(
            delete(GscImportRunModel).where(GscImportRunModel.gsc_property_id.in_(demo_gsc_ids))
        )
        await session.execute(delete(GscPropertyModel).where(GscPropertyModel.id.in_(demo_gsc_ids)))

    demo_ga4_ids = list(
        await session.scalars(
            select(AnalyticsPropertyModel.id).where(
                AnalyticsPropertyModel.property_code.in_(DEMO_GA4_CODES)
            )
        )
    )
    if demo_ga4_ids:
        await session.execute(
            delete(Ga4ItemDailyFactModel).where(Ga4ItemDailyFactModel.property_id.in_(demo_ga4_ids))
        )
        await session.execute(
            delete(AnalyticsImportRunModel).where(
                AnalyticsImportRunModel.property_id.in_(demo_ga4_ids)
            )
        )
        await session.execute(
            delete(AnalyticsPropertyModel).where(AnalyticsPropertyModel.id.in_(demo_ga4_ids))
        )

    demo_ads_ids = list(
        await session.scalars(
            select(AdsAccountModel.id).where(
                or_(
                    AdsAccountModel.account_code.in_(DEMO_ADS_CODES),
                    AdsAccountModel.customer_id.in_(DEMO_ADS_CUSTOMER_IDS),
                )
            )
        )
    )
    if demo_ads_ids:
        await session.execute(
            delete(AdsProductDailyFactModel).where(
                AdsProductDailyFactModel.account_id.in_(demo_ads_ids)
            )
        )
        await session.execute(
            delete(AdsCampaignDailyFactModel).where(
                AdsCampaignDailyFactModel.account_id.in_(demo_ads_ids)
            )
        )
        await session.execute(
            delete(AdsImportRunModel).where(AdsImportRunModel.account_id.in_(demo_ads_ids))
        )
        await session.execute(delete(AdsAccountModel).where(AdsAccountModel.id.in_(demo_ads_ids)))

    # Defensive cleanup of orphaned demo canonical slugs from partial previous runs.
    await session.execute(
        delete(CanonicalProductModel).where(CanonicalProductModel.canonical_slug.like("demo-%"))
    )


def _make_source_product(
    *,
    source_system_id: int,
    canonical_product_id: int,
    run_id: int,
    external_id: str,
    sku: str | None,
    gtin: str | None,
    mpn: str | None,
    title: str,
    price: Decimal,
    currency: str,
    stock_status: StockStatus,
    stock_quantity: int | None,
    category_name: str,
    permalink: str,
    primary_image_url: str | None = None,
    primary_thumbnail_url: str | None = None,
    primary_image_alt: str | None = None,
    primary_image_external_id: str | None = None,
) -> SourceProductModel:
    status_lit: ProductStatus = "publish"
    type_lit: ProductType = "simple"
    raw_images: list[dict[str, object]] = []
    if primary_image_url is not None or primary_thumbnail_url is not None:
        raw_images.append(
            {
                "id": primary_image_external_id or f"demo-img-{external_id}",
                "src": primary_image_url or "",
                "thumbnail": primary_thumbnail_url or "",
                "alt": primary_image_alt or "",
            }
        )
    return SourceProductModel(
        source_system_id=source_system_id,
        canonical_product_id=canonical_product_id,
        last_imported_run_id=run_id,
        external_id=external_id,
        sku=sku,
        gtin=gtin,
        mpn=mpn,
        dcatalogo_id=None,
        parent_external_id=None,
        variant_attributes=None,
        language_code="es" if currency == "EUR" else "en",
        catalog_visibility="visible",
        title=title,
        description=f"Synthetic offline demo specification for {title}.",
        short_description=title,
        status=status_lit,
        product_type=type_lit,
        price_amount=price,
        regular_price_amount=price,
        sale_price_amount=None,
        currency=currency,
        stock_status=stock_status,
        stock_quantity=stock_quantity,
        manage_stock=stock_quantity is not None,
        virtual=False,
        downloadable=False,
        attributes=None,
        category_name=category_name,
        permalink=permalink,
        primary_image_url=primary_image_url,
        primary_thumbnail_url=primary_thumbnail_url,
        primary_image_alt=primary_image_alt,
        primary_image_external_id=primary_image_external_id,
        source_modified_at=DEMO_SEED_TIMESTAMP,
        is_active=True,
        content_hash=compute_product_content_hash(
            sku=sku,
            gtin=gtin,
            mpn=mpn,
            title=title,
            status=status_lit,
            product_type=type_lit,
            price_amount=price,
            currency=currency,
            stock_status=stock_status,
            stock_quantity=stock_quantity,
            category_name=category_name,
            permalink=permalink,
            primary_image_url=primary_image_url,
            primary_thumbnail_url=primary_thumbnail_url,
            primary_image_alt=primary_image_alt,
            primary_image_external_id=primary_image_external_id,
        ),
        raw_payload={
            "id": external_id,
            "sku": sku,
            "name": title,
            "images": raw_images,
            "synthetic_demo": True,
        },
        first_seen_at=DEMO_SEED_TIMESTAMP,
        last_seen_at=DEMO_SEED_TIMESTAMP,
    )


async def seed_offline_demo_dataset(
    session_factory: async_sessionmaker[AsyncSession],
) -> DemoSeedSummary:
    """Idempotently seed a self-contained offline multi-store synthetic dataset.

    Covers:
    - Two isolated stores (`demo_store_eu` EUR and `demo_store_us` USD)
    - Disambiguated category names (`Storage` x2 under `demo_store_eu`)
    - WPML localized URLs plus `wpml_display_fallback`
    - Valid matched SKUs, zero-activity product, missing-SKU product,
      duplicate-SKU ambiguity (`SSD`), identifier history transitions/conflicts,
      legacy incompatible-currency GA4 property, and Ads campaign residual spend.
    """
    async with session_factory() as session, session.begin():
        await _cleanup_demo_records(session)
        await session.flush()

        eu_source = SourceSystemModel(
            code=DEMO_STORE_EU_CODE,
            name="Demo Refurbished Hardware EU (Synthetic)",
            source_type="woocommerce",
            canonical_hosts=["demo-eu.example.com"],
            local_hosts=["demo-eu.local.test"],
        )
        us_source = SourceSystemModel(
            code=DEMO_STORE_US_CODE,
            name="Demo Refurbished Hardware US (Synthetic)",
            source_type="woocommerce",
            canonical_hosts=["demo-us.example.com"],
            local_hosts=["demo-us.local.test"],
        )
        session.add_all([eu_source, us_source])
        await session.flush()

        eu_run = IngestionRunModel(
            source_system_id=eu_source.id,
            fixture_name="synthetic:demo_store_eu",
            status="succeeded",
            records_total=8,
            records_created=8,
            started_at=DEMO_SEED_TIMESTAMP,
            finished_at=DEMO_SEED_TIMESTAMP,
        )
        us_run = IngestionRunModel(
            source_system_id=us_source.id,
            fixture_name="synthetic:demo_store_us",
            status="succeeded",
            records_total=1,
            records_created=1,
            started_at=DEMO_SEED_TIMESTAMP,
            finished_at=DEMO_SEED_TIMESTAMP,
        )
        loc_run = LocalizationSyncRunModel(
            source_system_id=eu_source.id,
            snapshot_id="demo-wpml-2026-11-22",
            snapshot_mode="complete",
            status="succeeded",
            primary_validated=2,
            records_total=6,
            records_created=6,
            started_at=DEMO_SEED_TIMESTAMP,
            finished_at=DEMO_SEED_TIMESTAMP,
        )
        session.add_all([eu_run, us_run, loc_run])
        await session.flush()

        # Categories (including colliding "Storage" labels for disambiguation verification)
        cat_eu_laptops = SourceCategoryModel(
            source_system_id=eu_source.id,
            external_category_id="cat-eu-laptops",
            name="Refurbished Laptops",
            slug="refurbished-laptops",
            is_authoritative_id=True,
        )
        cat_eu_servers = SourceCategoryModel(
            source_system_id=eu_source.id,
            external_category_id="cat-eu-servers",
            name="Enterprise Hardware",
            slug="enterprise-hardware",
            is_authoritative_id=True,
        )
        cat_eu_storage_sas = SourceCategoryModel(
            source_system_id=eu_source.id,
            external_category_id="cat-eu-storage-sas",
            name="Storage",
            slug="storage-sas",
            is_authoritative_id=True,
        )
        cat_eu_storage_nvme = SourceCategoryModel(
            source_system_id=eu_source.id,
            external_category_id="cat-eu-storage-nvme",
            name="Storage",
            slug="storage-nvme",
            is_authoritative_id=True,
        )
        cat_us_laptops = SourceCategoryModel(
            source_system_id=us_source.id,
            external_category_id="cat-us-laptops",
            name="Refurbished Laptops",
            slug="refurbished-laptops-us",
            is_authoritative_id=True,
        )
        session.add_all(
            [
                cat_eu_laptops,
                cat_eu_servers,
                cat_eu_storage_sas,
                cat_eu_storage_nvme,
                cat_us_laptops,
            ]
        )
        await session.flush()

        product_specs: list[dict[str, Any]] = [
            {
                "key": "eu_pro_1",
                "source_id": eu_source.id,
                "run_id": eu_run.id,
                "ext": "9001",
                "sku": "DEMO-PRO-001",
                "gtin": "8400000000011",
                "mpn": "MPN-DEMO-001",
                "title": "Demo Pro Workstation 14 (Refurbished)",
                "price": Decimal("399.00"),
                "currency": "EUR",
                "stock_status": "instock",
                "stock_qty": 14,
                "category_name": "Refurbished Laptops",
                "permalink": "https://demo-eu.example.com/producto/demo-pro-workstation-14/",
                "cats": [(cat_eu_laptops.id, 0, True), (cat_eu_storage_sas.id, 1, False)],
            },
            {
                "key": "eu_pro_2",
                "source_id": eu_source.id,
                "run_id": eu_run.id,
                "ext": "9002",
                "sku": "DEMO-PRO-002",
                "gtin": "8400000000028",
                "mpn": "MPN-DEMO-002",
                "title": "Demo Ultrabook 13 (Refurbished)",
                "price": Decimal("249.00"),
                "currency": "EUR",
                "stock_status": "instock",
                "stock_qty": 9,
                "category_name": "Refurbished Laptops",
                "permalink": "https://demo-eu.example.com/producto/demo-ultrabook-13/",
                "cats": [(cat_eu_laptops.id, 0, True)],
            },
            {
                "key": "eu_zero",
                "source_id": eu_source.id,
                "run_id": eu_run.id,
                "ext": "9003",
                "sku": "DEMO-ZERO-003",
                "gtin": "8400000000035",
                "mpn": "MPN-DEMO-003",
                "title": "Demo Managed Switch 24P",
                "price": Decimal("149.00"),
                "currency": "EUR",
                "stock_status": "instock",
                "stock_qty": 4,
                "category_name": "Enterprise Hardware",
                "permalink": "https://demo-eu.example.com/producto/demo-managed-switch-24p/",
                "cats": [(cat_eu_servers.id, 0, True)],
            },
            {
                "key": "eu_nosku",
                "source_id": eu_source.id,
                "run_id": eu_run.id,
                "ext": "9004",
                "sku": None,
                "gtin": None,
                "mpn": None,
                "title": "Demo Rack Rail Bracket (No SKU)",
                "price": Decimal("89.00"),
                "currency": "EUR",
                "stock_status": "outofstock",
                "stock_qty": 0,
                "category_name": "Enterprise Hardware",
                "permalink": "https://demo-eu.example.com/producto/demo-rack-rail-bracket/",
                "cats": [(cat_eu_servers.id, 0, True)],
            },
            {
                "key": "eu_ssd_sas",
                "source_id": eu_source.id,
                "run_id": eu_run.id,
                "ext": "9005",
                "sku": "SSD",
                "gtin": "8400000000059",
                "mpn": "MPN-SSD-SAS",
                "title": "Demo Enterprise SSD 480GB SAS",
                "price": Decimal("129.00"),
                "currency": "EUR",
                "stock_status": "instock",
                "stock_qty": 18,
                "category_name": "Storage",
                "permalink": "https://demo-eu.example.com/producto/demo-ssd-480-sas/",
                "cats": [(cat_eu_storage_sas.id, 0, True)],
            },
            {
                "key": "eu_ssd_nvme",
                "source_id": eu_source.id,
                "run_id": eu_run.id,
                "ext": "9006",
                "sku": "SSD",
                "gtin": "8400000000066",
                "mpn": "MPN-SSD-NVME",
                "title": "Demo Enterprise SSD 480GB NVMe",
                "price": Decimal("139.00"),
                "currency": "EUR",
                "stock_status": "instock",
                "stock_qty": 11,
                "category_name": "Storage",
                "permalink": "https://demo-eu.example.com/producto/demo-ssd-480-nvme/",
                "cats": [(cat_eu_storage_nvme.id, 0, True)],
            },
            {
                "key": "eu_conflict",
                "source_id": eu_source.id,
                "run_id": eu_run.id,
                "ext": "9007",
                "sku": "DEMO-CONFLICT-005",
                "gtin": "8400000000073",
                "mpn": "MPN-CONFLICT-005",
                "title": "Demo Xeon Tower T5 (Reassigned SKU)",
                "price": Decimal("599.00"),
                "currency": "EUR",
                "stock_status": "instock",
                "stock_qty": 3,
                "category_name": "Enterprise Hardware",
                "permalink": "https://demo-eu.example.com/producto/demo-xeon-tower-t5/",
                "cats": [(cat_eu_servers.id, 0, True)],
            },
            {
                "key": "eu_curr_legacy",
                "source_id": eu_source.id,
                "run_id": eu_run.id,
                "ext": "9008",
                "sku": "DEMO-CURR-006",
                "gtin": "8400000000080",
                "mpn": "MPN-CURR-006",
                "title": "Demo Thin Client M2 (Legacy Currency Test)",
                "price": Decimal("199.00"),
                "currency": "EUR",
                "stock_status": "instock",
                "stock_qty": 7,
                "category_name": "Enterprise Hardware",
                "permalink": "https://demo-eu.example.com/producto/demo-thin-client-m2/",
                "cats": [(cat_eu_servers.id, 0, True)],
            },
            {
                "key": "us_pro_1",
                "source_id": us_source.id,
                "run_id": us_run.id,
                "ext": "9501",
                "sku": "DEMO-PRO-001",
                "gtin": "8400000000011",
                "mpn": "MPN-DEMO-001",
                "title": "Demo Pro Workstation 14 (US Edition)",
                "price": Decimal("449.00"),
                "currency": "USD",
                "stock_status": "instock",
                "stock_qty": 10,
                "category_name": "Refurbished Laptops",
                "permalink": "https://demo-us.example.com/product/demo-pro-workstation-14-us/",
                "cats": [(cat_us_laptops.id, 0, True)],
            },
        ]

        products_by_key: dict[str, SourceProductModel] = {}
        category_links_count = 0
        history_rows_count = 0

        demo_media_by_key: dict[str, tuple[str | None, str | None, str | None, str | None]] = {
            "eu_pro_1": (
                "/demo-media/laptop.svg",
                "/demo-media/laptop-thumb.svg",
                "Demo Pro Workstation 14 synthetic laptop illustration",
                "demo-img-9001",
            ),
            "eu_pro_2": (
                "/demo-media/laptop.svg",
                "/demo-media/laptop-thumb.svg",
                "Demo Ultrabook 13 synthetic laptop illustration",
                "demo-img-9002",
            ),
            "eu_zero": (
                "/demo-media/server.svg",
                "/demo-media/server-thumb.svg",
                "Demo Managed Switch 24P synthetic rack illustration",
                "demo-img-9003",
            ),
            # Intentionally missing image metadata (exercises missing-image fallback)
            "eu_nosku": (None, None, None, None),
            "eu_ssd_sas": (
                "/demo-media/storage.svg",
                "/demo-media/storage-thumb.svg",
                "Demo Enterprise SSD 480GB synthetic storage illustration",
                "demo-img-9005",
            ),
            "eu_ssd_nvme": (
                "/demo-media/storage.svg",
                "/demo-media/storage-thumb.svg",
                "Demo Enterprise SSD 480GB synthetic storage illustration",
                "demo-img-9006",
            ),
            "eu_conflict": (
                "/demo-media/desktop.svg",
                "/demo-media/desktop-thumb.svg",
                "Demo Xeon Tower T5 synthetic workstation illustration",
                "demo-img-9007",
            ),
            # Missing thumbnail with valid main image (exercises strict thumbnail policy)
            "eu_curr_legacy": (
                "/demo-media/dock.svg",
                None,
                "Demo Thin Client M2 synthetic compact hardware illustration",
                "demo-img-9008",
            ),
            "us_pro_1": (
                "/demo-media/monitor.svg",
                "/demo-media/monitor-thumb.svg",
                "Demo Pro Workstation 14 US synthetic display illustration",
                "demo-img-9501",
            ),
        }

        for spec in product_specs:
            canonical = CanonicalProductModel(
                canonical_slug=f"demo-{spec['key']}-{spec['ext']}",
                title=spec["title"],
            )
            session.add(canonical)
            await session.flush()

            img_url, thumb_url, img_alt, img_ext_id = demo_media_by_key.get(
                spec["key"], (None, None, None, None)
            )
            sp = _make_source_product(
                source_system_id=spec["source_id"],
                canonical_product_id=canonical.id,
                run_id=spec["run_id"],
                external_id=spec["ext"],
                sku=spec["sku"],
                gtin=spec["gtin"],
                mpn=spec["mpn"],
                title=spec["title"],
                price=spec["price"],
                currency=spec["currency"],
                stock_status=spec["stock_status"],
                stock_quantity=spec["stock_qty"],
                category_name=spec["category_name"],
                permalink=spec["permalink"],
                primary_image_url=img_url,
                primary_thumbnail_url=thumb_url,
                primary_image_alt=img_alt,
                primary_image_external_id=img_ext_id,
            )
            session.add(sp)
            await session.flush()
            products_by_key[spec["key"]] = sp

            for cat_id, pos, is_primary in spec["cats"]:
                session.add(
                    SourceProductCategoryModel(
                        source_product_id=sp.id,
                        source_category_id=cat_id,
                        position=pos,
                        is_primary=is_primary,
                    )
                )
                category_links_count += 1

            # Initial identifier history row
            if spec["key"] == "eu_pro_1":
                session.add_all(
                    [
                        SourceProductIdentifierHistoryModel(
                            source_system_id=sp.source_system_id,
                            source_product_id=sp.id,
                            external_id=sp.external_id,
                            sku="DEMO-PRO-001-OLD",
                            gtin=sp.gtin,
                            mpn=sp.mpn,
                            is_active=True,
                            change_kind="initial",
                            conflict_status="none",
                            ingestion_run_id=sp.last_imported_run_id,
                            observed_at=datetime(2026, 10, 19, 8, 0, 0, tzinfo=UTC),
                        ),
                        SourceProductIdentifierHistoryModel(
                            source_system_id=sp.source_system_id,
                            source_product_id=sp.id,
                            external_id=sp.external_id,
                            sku="DEMO-PRO-001",
                            gtin=sp.gtin,
                            mpn=sp.mpn,
                            is_active=True,
                            change_kind="sku_changed",
                            conflict_status="none",
                            ingestion_run_id=sp.last_imported_run_id,
                            observed_at=DEMO_SEED_TIMESTAMP,
                        ),
                    ]
                )
                history_rows_count += 2
            elif spec["key"] == "eu_conflict":
                session.add_all(
                    [
                        SourceProductIdentifierHistoryModel(
                            source_system_id=sp.source_system_id,
                            source_product_id=sp.id,
                            external_id=sp.external_id,
                            sku="DEMO-OLD-005",
                            gtin=sp.gtin,
                            mpn=sp.mpn,
                            is_active=True,
                            change_kind="initial",
                            conflict_status="none",
                            ingestion_run_id=sp.last_imported_run_id,
                            observed_at=datetime(2026, 10, 19, 8, 0, 0, tzinfo=UTC),
                        ),
                        SourceProductIdentifierHistoryModel(
                            source_system_id=sp.source_system_id,
                            source_product_id=sp.id,
                            external_id=sp.external_id,
                            sku="DEMO-CONFLICT-005",
                            gtin=sp.gtin,
                            mpn=sp.mpn,
                            is_active=True,
                            change_kind="sku_changed",
                            conflict_status="multi_product_collision",
                            conflict_details={
                                "previous_sku": "DEMO-OLD-005",
                                "colliding_external_id": "9099",
                            },
                            ingestion_run_id=sp.last_imported_run_id,
                            observed_at=DEMO_SEED_TIMESTAMP,
                        ),
                    ]
                )
                history_rows_count += 2
            else:
                session.add(
                    SourceProductIdentifierHistoryModel(
                        source_system_id=sp.source_system_id,
                        source_product_id=sp.id,
                        external_id=sp.external_id,
                        sku=sp.sku,
                        gtin=sp.gtin,
                        mpn=sp.mpn,
                        is_active=True,
                        change_kind="initial",
                        conflict_status="none",
                        ingestion_run_id=sp.last_imported_run_id,
                        observed_at=DEMO_SEED_TIMESTAMP,
                    )
                )
                history_rows_count += 1

        # WPML URL aliases including explicit wpml_display_fallback on DE
        pro1_eu = products_by_key["eu_pro_1"]
        pro2_eu = products_by_key["eu_pro_2"]
        aliases = [
            SourceProductUrlAliasModel(
                source_system_id=eu_source.id,
                source_product_id=pro1_eu.id,
                normalized_path="/producto/demo-pro-workstation-14/",
                reference_url="https://demo-eu.example.com/producto/demo-pro-workstation-14/",
                language_code="es",
                alias_type="wpml_translation",
                provenance="demo_wpml_snapshot",
                wpml_trid="demo-trid-9001",
                localized_post_id="9001",
                localized_post_status="publish",
                snapshot_id="demo-wpml-2026-11-22",
                verification_method="synthetic_demo",
            ),
            SourceProductUrlAliasModel(
                source_system_id=eu_source.id,
                source_product_id=pro1_eu.id,
                normalized_path="/en/product/demo-pro-workstation-14/",
                reference_url="https://demo-eu.example.com/en/product/demo-pro-workstation-14/",
                language_code="en",
                alias_type="wpml_translation",
                provenance="demo_wpml_snapshot",
                wpml_trid="demo-trid-9001",
                localized_post_id="19001",
                localized_post_status="publish",
                snapshot_id="demo-wpml-2026-11-22",
                verification_method="synthetic_demo",
            ),
            SourceProductUrlAliasModel(
                source_system_id=eu_source.id,
                source_product_id=pro1_eu.id,
                normalized_path="/fr/produit/demo-pro-workstation-14/",
                reference_url="https://demo-eu.example.com/fr/produit/demo-pro-workstation-14/",
                language_code="fr",
                alias_type="wpml_translation",
                provenance="demo_wpml_snapshot",
                wpml_trid="demo-trid-9001",
                localized_post_id="29001",
                localized_post_status="publish",
                snapshot_id="demo-wpml-2026-11-22",
                verification_method="synthetic_demo",
            ),
            SourceProductUrlAliasModel(
                source_system_id=eu_source.id,
                source_product_id=pro1_eu.id,
                normalized_path="/pt-pt/produto/demo-pro-workstation-14/",
                reference_url="https://demo-eu.example.com/pt-pt/produto/demo-pro-workstation-14/",
                language_code="pt-pt",
                alias_type="wpml_translation",
                provenance="demo_wpml_snapshot",
                wpml_trid="demo-trid-9001",
                localized_post_id="39001",
                localized_post_status="publish",
                snapshot_id="demo-wpml-2026-11-22",
                verification_method="synthetic_demo",
            ),
            SourceProductUrlAliasModel(
                source_system_id=eu_source.id,
                source_product_id=pro1_eu.id,
                normalized_path="/de/produkt/demo-pro-workstation-14/",
                reference_url="https://demo-eu.example.com/de/produkt/demo-pro-workstation-14/",
                language_code="de",
                alias_type="wpml_display_fallback",
                provenance="demo_wpml_snapshot",
                wpml_trid="demo-trid-9001",
                localized_post_id="49001",
                localized_post_status="publish",
                snapshot_id="demo-wpml-2026-11-22",
                verification_method="synthetic_demo",
            ),
            SourceProductUrlAliasModel(
                source_system_id=eu_source.id,
                source_product_id=pro2_eu.id,
                normalized_path="/en/product/demo-ultrabook-13/",
                reference_url="https://demo-eu.example.com/en/product/demo-ultrabook-13/",
                language_code="en",
                alias_type="wpml_translation",
                provenance="demo_wpml_snapshot",
                wpml_trid="demo-trid-9002",
                localized_post_id="19002",
                localized_post_status="publish",
                snapshot_id="demo-wpml-2026-11-22",
                verification_method="synthetic_demo",
            ),
        ]
        session.add_all(aliases)

        # Cross-store pending candidate (EU 9001 <-> US 9501 on identical SKU/GTIN)
        pro1_us = products_by_key["us_pro_1"]
        left_id, right_id = sorted([pro1_eu.id, pro1_us.id])
        session.add(
            MatchCandidateModel(
                left_source_product_id=left_id,
                right_source_product_id=right_id,
                rule_name="exact_sku_gtin",
                confidence_score=Decimal("0.950"),
                evidence={
                    "left_source": DEMO_STORE_EU_CODE,
                    "right_source": DEMO_STORE_US_CODE,
                    "sku": "DEMO-PRO-001",
                    "gtin": "8400000000011",
                    "synthetic_demo": True,
                },
                status="pending",
            )
        )

        # GSC properties & partial coverage facts
        gsc_eu = GscPropertyModel(
            property_code="demo-gsc-eu",
            display_name="Demo EU GSC (Synthetic)",
            site_url="sc-domain:demo-eu.example.com",
            canonical_hosts=["demo-eu.example.com"],
            snapshot_hosts=["demo-eu.local.test"],
            eligible_source_codes=[DEMO_STORE_EU_CODE],
            search_type=GSC_SEARCH_TYPE_WEB,
            source_kind="synthetic",
        )
        gsc_us = GscPropertyModel(
            property_code="demo-gsc-us",
            display_name="Demo US GSC (Synthetic)",
            site_url="sc-domain:demo-us.example.com",
            canonical_hosts=["demo-us.example.com"],
            snapshot_hosts=["demo-us.local.test"],
            eligible_source_codes=[DEMO_STORE_US_CODE],
            search_type=GSC_SEARCH_TYPE_WEB,
            source_kind="synthetic",
        )
        session.add_all([gsc_eu, gsc_us])
        await session.flush()

        gsc_run_eu = GscImportRunModel(
            gsc_property_id=gsc_eu.id,
            report_definition=ACTIVE_GSC_REPORT_DEFINITION,
            fixture_name="synthetic:demo_gsc_eu",
            date_start=DEMO_WINDOW_START,
            date_end=DEMO_WINDOW_END,
            search_type=GSC_SEARCH_TYPE_WEB,
            data_state="final",
            status="succeeded",
            records_total=3,
            records_created=3,
            quality_metadata={"pagination_complete": True, "synthetic_demo": True},
            started_at=DEMO_SEED_TIMESTAMP,
            finished_at=DEMO_SEED_TIMESTAMP,
        )
        gsc_run_us = GscImportRunModel(
            gsc_property_id=gsc_us.id,
            report_definition=ACTIVE_GSC_REPORT_DEFINITION,
            fixture_name="synthetic:demo_gsc_us",
            date_start=DEMO_WINDOW_START,
            date_end=DEMO_WINDOW_END,
            search_type=GSC_SEARCH_TYPE_WEB,
            data_state="final",
            status="succeeded",
            records_total=1,
            records_created=1,
            quality_metadata={"pagination_complete": True, "synthetic_demo": True},
            started_at=DEMO_SEED_TIMESTAMP,
            finished_at=DEMO_SEED_TIMESTAMP,
        )
        session.add_all([gsc_run_eu, gsc_run_us])
        await session.flush()

        gsc_specs = [
            (
                gsc_eu.id,
                gsc_run_eu.id,
                date(2026, 11, 10),
                "https://demo-eu.example.com/producto/demo-pro-workstation-14/",
                "/producto/demo-pro-workstation-14/",
                65,
                1300,
                Decimal("4.2"),
            ),
            (
                gsc_eu.id,
                gsc_run_eu.id,
                date(2026, 11, 11),
                "https://demo-eu.example.com/en/product/demo-pro-workstation-14/",
                "/en/product/demo-pro-workstation-14/",
                25,
                500,
                Decimal("6.0"),
            ),
            (
                gsc_eu.id,
                gsc_run_eu.id,
                date(2026, 11, 10),
                "https://demo-eu.example.com/producto/demo-ultrabook-13/",
                "/producto/demo-ultrabook-13/",
                40,
                950,
                Decimal("7.5"),
            ),
            (
                gsc_us.id,
                gsc_run_us.id,
                date(2026, 11, 10),
                "https://demo-us.example.com/product/demo-pro-workstation-14-us/",
                "/product/demo-pro-workstation-14-us/",
                55,
                1100,
                Decimal("5.1"),
            ),
        ]
        for prop_id, run_id, rdate, raw_url, norm_path, clicks, imps, pos in gsc_specs:
            session.add(
                GscPageDailyFactModel(
                    gsc_property_id=prop_id,
                    last_import_run_id=run_id,
                    report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                    search_type=GSC_SEARCH_TYPE_WEB,
                    report_date=rdate,
                    raw_page_url=raw_url,
                    normalized_path=norm_path,
                    clicks=clicks,
                    impressions=imps,
                    reported_position=pos,
                    position_impressions_sum=pos * Decimal(imps),
                    content_hash=compute_gsc_fact_content_hash(
                        report_date=rdate,
                        search_type=GSC_SEARCH_TYPE_WEB,
                        raw_page_url=raw_url,
                        clicks=clicks,
                        impressions=imps,
                        reported_position=pos,
                    ),
                )
            )

        # GA4 properties (preferred EUR, incompatible legacy USD, US USD)
        ga4_eu = AnalyticsPropertyModel(
            property_code="demo-ga4-eu",
            ga4_property_id="999100001",
            display_name="Demo EU GA4 (EUR Preferred)",
            time_zone="Europe/Madrid",
            currency_code="EUR",
            eligible_source_codes=[DEMO_STORE_EU_CODE],
            item_id_strategy="sku",
            source_kind="synthetic",
            lifecycle_status="active",
            is_preferred=True,
        )
        ga4_eu_legacy_usd = AnalyticsPropertyModel(
            property_code="demo-ga4-eu-usd-legacy",
            ga4_property_id="999100002",
            display_name="Demo EU GA4 Legacy (Incompatible USD)",
            time_zone="Europe/Madrid",
            currency_code="USD",
            eligible_source_codes=[DEMO_STORE_EU_CODE],
            item_id_strategy="sku",
            source_kind="synthetic",
            lifecycle_status="legacy",
            is_preferred=False,
        )
        ga4_us = AnalyticsPropertyModel(
            property_code="demo-ga4-us",
            ga4_property_id="999200001",
            display_name="Demo US GA4 (USD Preferred)",
            time_zone="America/New_York",
            currency_code="USD",
            eligible_source_codes=[DEMO_STORE_US_CODE],
            item_id_strategy="sku",
            source_kind="synthetic",
            lifecycle_status="active",
            is_preferred=True,
        )
        session.add_all([ga4_eu, ga4_eu_legacy_usd, ga4_us])
        await session.flush()

        ga4_run_eu = AnalyticsImportRunModel(
            property_id=ga4_eu.id,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
            fixture_name="synthetic:demo_ga4_eu",
            currency_code="EUR",
            date_start=DEMO_WINDOW_START,
            date_end=DEMO_WINDOW_END,
            status="succeeded",
            records_total=3,
            records_created=3,
            started_at=DEMO_SEED_TIMESTAMP,
            finished_at=DEMO_SEED_TIMESTAMP,
        )
        ga4_run_eu_legacy = AnalyticsImportRunModel(
            property_id=ga4_eu_legacy_usd.id,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
            fixture_name="synthetic:demo_ga4_eu_usd_legacy",
            currency_code="USD",
            date_start=DEMO_WINDOW_START,
            date_end=DEMO_WINDOW_END,
            status="succeeded",
            records_total=1,
            records_created=1,
            started_at=DEMO_SEED_TIMESTAMP,
            finished_at=DEMO_SEED_TIMESTAMP,
        )
        ga4_run_us = AnalyticsImportRunModel(
            property_id=ga4_us.id,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
            fixture_name="synthetic:demo_ga4_us",
            currency_code="USD",
            date_start=DEMO_WINDOW_START,
            date_end=DEMO_WINDOW_END,
            status="succeeded",
            records_total=1,
            records_created=1,
            started_at=DEMO_SEED_TIMESTAMP,
            finished_at=DEMO_SEED_TIMESTAMP,
        )
        session.add_all([ga4_run_eu, ga4_run_eu_legacy, ga4_run_us])
        await session.flush()

        ga4_specs = [
            (
                ga4_eu.id,
                ga4_run_eu.id,
                date(2026, 11, 10),
                "DEMO-PRO-001",
                "EUR",
                420,
                48,
                6,
                Decimal("2394.00"),
            ),
            (
                ga4_eu.id,
                ga4_run_eu.id,
                date(2026, 11, 10),
                "DEMO-PRO-002",
                "EUR",
                180,
                16,
                4,
                Decimal("996.00"),
            ),
            (
                ga4_eu.id,
                ga4_run_eu.id,
                date(2026, 11, 10),
                "SSD",
                "EUR",
                90,
                9,
                3,
                Decimal("387.00"),
            ),
            (
                ga4_eu_legacy_usd.id,
                ga4_run_eu_legacy.id,
                date(2026, 11, 10),
                "DEMO-CURR-006",
                "USD",
                50,
                5,
                1,
                Decimal("219.00"),
            ),
            (
                ga4_us.id,
                ga4_run_us.id,
                date(2026, 11, 10),
                "DEMO-PRO-001",
                "USD",
                260,
                22,
                3,
                Decimal("1347.00"),
            ),
        ]
        for prop_id, run_id, rdate, item_id, curr, viewed, carted, purchased, rev in ga4_specs:
            session.add(
                Ga4ItemDailyFactModel(
                    property_id=prop_id,
                    last_import_run_id=run_id,
                    report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                    report_date=rdate,
                    item_id=item_id,
                    item_variant="",
                    normalized_item_variant="",
                    currency_code=curr,
                    items_viewed=viewed,
                    items_added_to_cart=carted,
                    items_purchased=purchased,
                    item_revenue=rev,
                    content_hash=compute_ga4_fact_content_hash(
                        report_date=rdate,
                        item_id=item_id,
                        normalized_item_variant="",
                        currency_code=curr,
                        items_viewed=viewed,
                        items_added_to_cart=carted,
                        items_purchased=purchased,
                        item_revenue=rev,
                    ),
                )
            )

        # Google Ads accounts, campaigns, and Shopping product facts (with RESIDUAL)
        ads_eu = AdsAccountModel(
            account_code="demo-ads-eu",
            customer_id="9990001001",
            display_name="Demo EU Ads (Synthetic EUR)",
            currency_code="EUR",
            time_zone="Europe/Madrid",
            eligible_source_codes=[DEMO_STORE_EU_CODE],
            merchant_ids=["990001"],
            source_kind="synthetic",
            lifecycle_status="active",
            is_preferred=True,
        )
        ads_us = AdsAccountModel(
            account_code="demo-ads-us",
            customer_id="9990002002",
            display_name="Demo US Ads (Synthetic USD)",
            currency_code="USD",
            time_zone="America/New_York",
            eligible_source_codes=[DEMO_STORE_US_CODE],
            merchant_ids=["990002"],
            source_kind="synthetic",
            lifecycle_status="active",
            is_preferred=True,
        )
        session.add_all([ads_eu, ads_us])
        await session.flush()

        ads_camp_run_eu = AdsImportRunModel(
            account_id=ads_eu.id,
            report_type="campaign",
            report_definition=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
            currency_code="EUR",
            date_start=DEMO_WINDOW_START,
            date_end=DEMO_WINDOW_END,
            status="succeeded",
            records_total=1,
            records_created=1,
            started_at=DEMO_SEED_TIMESTAMP,
            finished_at=DEMO_SEED_TIMESTAMP,
        )
        ads_prod_run_eu = AdsImportRunModel(
            account_id=ads_eu.id,
            report_type="product",
            report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
            currency_code="EUR",
            date_start=DEMO_WINDOW_START,
            date_end=DEMO_WINDOW_END,
            status="succeeded",
            records_total=3,
            records_created=3,
            started_at=DEMO_SEED_TIMESTAMP,
            finished_at=DEMO_SEED_TIMESTAMP,
        )
        ads_camp_run_us = AdsImportRunModel(
            account_id=ads_us.id,
            report_type="campaign",
            report_definition=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
            currency_code="USD",
            date_start=DEMO_WINDOW_START,
            date_end=DEMO_WINDOW_END,
            status="succeeded",
            records_total=1,
            records_created=1,
            started_at=DEMO_SEED_TIMESTAMP,
            finished_at=DEMO_SEED_TIMESTAMP,
        )
        ads_prod_run_us = AdsImportRunModel(
            account_id=ads_us.id,
            report_type="product",
            report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
            currency_code="USD",
            date_start=DEMO_WINDOW_START,
            date_end=DEMO_WINDOW_END,
            status="succeeded",
            records_total=1,
            records_created=1,
            started_at=DEMO_SEED_TIMESTAMP,
            finished_at=DEMO_SEED_TIMESTAMP,
        )
        session.add_all([ads_camp_run_eu, ads_prod_run_eu, ads_camp_run_us, ads_prod_run_us])
        await session.flush()

        session.add_all(
            [
                AdsCampaignDailyFactModel(
                    account_id=ads_eu.id,
                    last_import_run_id=ads_camp_run_eu.id,
                    report_definition=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
                    report_date=date(2026, 11, 10),
                    campaign_id="demo-camp-eu-1",
                    campaign_name="Demo_EU_Shopping",
                    campaign_status="ENABLED",
                    advertising_channel_type="PERFORMANCE_MAX",
                    currency_code="EUR",
                    impressions=2400,
                    clicks=140,
                    cost_micros=70_000_000,
                    conversions=Decimal("2.000000"),
                    conversions_value=Decimal("632.000000"),
                    content_hash=compute_ads_campaign_content_hash(
                        report_date=date(2026, 11, 10),
                        campaign_id="demo-camp-eu-1",
                        campaign_name="Demo_EU_Shopping",
                        campaign_status="ENABLED",
                        advertising_channel_type="PERFORMANCE_MAX",
                        currency_code="EUR",
                        impressions=2400,
                        clicks=140,
                        cost_micros=70_000_000,
                        conversions=Decimal("2.000000"),
                        conversions_value=Decimal("632.000000"),
                    ),
                ),
                AdsCampaignDailyFactModel(
                    account_id=ads_eu.id,
                    last_import_run_id=ads_camp_run_eu.id,
                    report_definition=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
                    report_date=date(2026, 11, 10),
                    campaign_id="demo-camp-eu-search",
                    campaign_name="Demo_EU_Search_Residual",
                    campaign_status="ENABLED",
                    advertising_channel_type="SEARCH",
                    currency_code="EUR",
                    impressions=800,
                    clicks=45,
                    cost_micros=20_000_000,
                    conversions=Decimal("0.000000"),
                    conversions_value=Decimal("0.000000"),
                    content_hash=compute_ads_campaign_content_hash(
                        report_date=date(2026, 11, 10),
                        campaign_id="demo-camp-eu-search",
                        campaign_name="Demo_EU_Search_Residual",
                        campaign_status="ENABLED",
                        advertising_channel_type="SEARCH",
                        currency_code="EUR",
                        impressions=800,
                        clicks=45,
                        cost_micros=20_000_000,
                        conversions=Decimal("0.000000"),
                        conversions_value=Decimal("0.000000"),
                    ),
                ),
                AdsCampaignDailyFactModel(
                    account_id=ads_us.id,
                    last_import_run_id=ads_camp_run_us.id,
                    report_definition=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
                    report_date=date(2026, 11, 10),
                    campaign_id="demo-camp-us-1",
                    campaign_name="Demo_US_Shopping",
                    campaign_status="ENABLED",
                    advertising_channel_type="SHOPPING",
                    currency_code="USD",
                    impressions=1200,
                    clicks=75,
                    cost_micros=40_000_000,
                    conversions=Decimal("1.000000"),
                    conversions_value=Decimal("449.000000"),
                    content_hash=compute_ads_campaign_content_hash(
                        report_date=date(2026, 11, 10),
                        campaign_id="demo-camp-us-1",
                        campaign_name="Demo_US_Shopping",
                        campaign_status="ENABLED",
                        advertising_channel_type="SHOPPING",
                        currency_code="USD",
                        impressions=1200,
                        clicks=75,
                        cost_micros=40_000_000,
                        conversions=Decimal("1.000000"),
                        conversions_value=Decimal("449.000000"),
                    ),
                ),
            ]
        )

        raw_lang_es, norm_lang_es = normalize_ads_product_language("es")
        raw_feed_es, norm_feed_es = normalize_ads_feed_label("es")
        raw_lang_en, norm_lang_en = normalize_ads_product_language("en")
        raw_feed_us, norm_feed_us = normalize_ads_feed_label("us")

        ads_prod_specs = [
            (
                ads_eu.id,
                ads_prod_run_eu.id,
                "demo-camp-eu-1",
                "Demo_EU_Shopping",
                "PERFORMANCE_MAX",
                "990001",
                "demo-pro-001",
                raw_lang_es,
                norm_lang_es,
                raw_feed_es,
                norm_feed_es,
                "EUR",
                1500,
                90,
                45_000_000,
                Decimal("1.000000"),
                Decimal("399.000000"),
            ),
            (
                ads_eu.id,
                ads_prod_run_eu.id,
                "demo-camp-eu-1",
                "Demo_EU_Shopping",
                "PERFORMANCE_MAX",
                "990001",
                "ssd",
                raw_lang_es,
                norm_lang_es,
                raw_feed_es,
                norm_feed_es,
                "EUR",
                450,
                25,
                12_000_000,
                Decimal("0.000000"),
                Decimal("0.000000"),
            ),
            (
                ads_eu.id,
                ads_prod_run_eu.id,
                "demo-camp-eu-1",
                "Demo_EU_Shopping",
                "PERFORMANCE_MAX",
                "990001",
                "DEMO-UNMATCHED-AD",
                raw_lang_es,
                norm_lang_es,
                raw_feed_es,
                norm_feed_es,
                "EUR",
                450,
                25,
                13_000_000,
                Decimal("1.000000"),
                Decimal("233.000000"),
            ),
            (
                ads_us.id,
                ads_prod_run_us.id,
                "demo-camp-us-1",
                "Demo_US_Shopping",
                "SHOPPING",
                "990002",
                "DEMO-PRO-001",
                raw_lang_en,
                norm_lang_en,
                raw_feed_us,
                norm_feed_us,
                "USD",
                1200,
                75,
                40_000_000,
                Decimal("1.000000"),
                Decimal("449.000000"),
            ),
        ]
        for (
            acc_id,
            run_id,
            cid,
            cname,
            chan,
            merch_id,
            raw_item,
            r_lang,
            n_lang,
            r_feed,
            n_feed,
            curr,
            imps,
            clicks,
            cost_micros,
            convs,
            conv_val,
        ) in ads_prod_specs:
            norm_sku = normalize_ads_sku(raw_item) or raw_item
            session.add(
                AdsProductDailyFactModel(
                    account_id=acc_id,
                    last_import_run_id=run_id,
                    report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                    report_date=date(2026, 11, 10),
                    campaign_id=cid,
                    campaign_name=cname,
                    advertising_channel_type=chan,
                    merchant_id=merch_id,
                    product_item_id=norm_sku,
                    raw_product_item_id=raw_item,
                    normalized_sku=norm_sku,
                    product_language=n_lang,
                    raw_product_language=r_lang,
                    product_feed_label=n_feed,
                    raw_feed_label=r_feed,
                    currency_code=curr,
                    impressions=imps,
                    clicks=clicks,
                    cost_micros=cost_micros,
                    conversions=convs,
                    conversions_value=conv_val,
                    content_hash=compute_ads_product_content_hash(
                        report_date=date(2026, 11, 10),
                        campaign_id=cid,
                        campaign_name=cname,
                        advertising_channel_type=chan,
                        merchant_id=merch_id,
                        product_item_id=norm_sku,
                        product_language=n_lang,
                        product_feed_label=n_feed,
                        currency_code=curr,
                        impressions=imps,
                        clicks=clicks,
                        cost_micros=cost_micros,
                        conversions=convs,
                        conversions_value=conv_val,
                    ),
                )
            )

    return DemoSeedSummary(
        sources=2,
        products=len(product_specs),
        categories=5,
        url_aliases=len(aliases),
        identifier_history_rows=history_rows_count,
        match_candidates=1,
        gsc_facts=len(gsc_specs),
        ga4_facts=len(ga4_specs),
        ads_campaign_facts=3,
        ads_product_facts=len(ads_prod_specs),
        date_start=DEMO_WINDOW_START,
        date_end=DEMO_WINDOW_END,
    )
