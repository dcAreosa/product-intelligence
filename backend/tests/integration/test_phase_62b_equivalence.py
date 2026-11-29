"""Characterization & behavioral-equivalence suite for Phase 6.2B consolidation.

Captures normalized JSON outputs from the pre-refactor Phase 6.2A baseline across
all representative intelligence endpoints, edge cases, and PrincipalContext scopes,
then verifies exact semantic and decimal/null equivalence throughout refactoring.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from product_intelligence.domain.ads import (
    ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
    ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
    AdsAccountConfig,
    AdsProductReportRow,
    compute_ads_product_content_hash,
    normalize_ads_feed_label,
    normalize_ads_product_language,
    normalize_ads_sku,
)
from product_intelligence.domain.analytics import (
    ACTIVE_GA4_REPORT_DEFINITION,
    AnalyticsPropertyConfig,
    compute_ga4_fact_content_hash,
)
from product_intelligence.domain.gsc import (
    ACTIVE_GSC_REPORT_DEFINITION,
    GSC_SEARCH_TYPE_WEB,
    GscPropertyConfig,
    compute_gsc_fact_content_hash,
)
from product_intelligence.domain.products import (
    NormalizedProductCategory,
    extract_categories_from_payload,
)
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.ads_repository import SqlAlchemyAdsIngestionRepository
from product_intelligence.infrastructure.db.analytics_repository import (
    SqlAlchemyAnalyticsIngestionRepository,
)
from product_intelligence.infrastructure.db.gsc_repository import SqlAlchemyGscIngestionRepository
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
    SourceCategoryModel,
    SourceProductCategoryModel,
    SourceProductIdentifierHistoryModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.product_repository import (
    sync_product_categories_for_records,
)
from product_intelligence.infrastructure.db.session import DatabaseManager
from product_intelligence.main import create_app

GOLDEN_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "phase_62b_golden.json"


async def _seed_char_fixture(db: DatabaseManager) -> dict[str, dict[str, int]]:
    now = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
    async with db.session_factory() as session, session.begin():
        for model in (
            AdsProductDailyFactModel,
            AdsCampaignDailyFactModel,
            AdsImportRunModel,
            AdsAccountModel,
            Ga4ItemDailyFactModel,
            AnalyticsImportRunModel,
            AnalyticsPropertyModel,
            GscPageDailyFactModel,
            GscImportRunModel,
            GscPropertyModel,
            MatchCandidateModel,
            LocalizationSyncRunModel,
            SourceProductUrlAliasModel,
            SourceProductIdentifierHistoryModel,
            SourceProductCategoryModel,
            SourceCategoryModel,
            SourceProductModel,
            CanonicalProductModel,
            IngestionRunModel,
            SourceSystemModel,
        ):
            await session.execute(delete(model))

        zoca = SourceSystemModel(
            code="zoca_woocommerce", name="Zoca WooCommerce", source_type="woocommerce_rest"
        )
        demo = SourceSystemModel(
            code="woocommerce_demo_eu", name="Demo Store EU", source_type="woocommerce"
        )
        session.add_all([zoca, demo])
        await session.flush()

        ing_zoca = IngestionRunModel(
            source_system_id=zoca.id,
            fixture_name="zoca:complete:es",
            status="succeeded",
            records_total=6,
            started_at=now,
            finished_at=now,
        )
        session.add(ing_zoca)
        await session.flush()

        c_fuji = CanonicalProductModel(canonical_slug="fuji00302", title="Fujitsu Q739 Tablet")
        c_peer = CanonicalProductModel(canonical_slug="peer001", title="Lenovo Tablet Pro")
        c_quiet = CanonicalProductModel(canonical_slug="quiet001", title="Quiet Instrumented Tab")
        c_unadv = CanonicalProductModel(canonical_slug="unadv001", title="Unadvertised Dock")
        c_amb_a = CanonicalProductModel(canonical_slug="amb-a", title="SSD 480GB Bulk")
        c_amb_b = CanonicalProductModel(canonical_slug="amb-b", title="SSD 480GB Retail")
        c_demo = CanonicalProductModel(canonical_slug="demo-tab", title="Demo EU Tablet")
        session.add_all([c_fuji, c_peer, c_quiet, c_unadv, c_amb_a, c_amb_b, c_demo])
        await session.flush()

        tab_3110 = [{"id": 3110, "name": "Tablets", "slug": "tablets-zoca"}]
        tab_2300 = [{"id": 2300, "name": "Tablets", "slug": "tablets-outdated"}]
        acc_4000 = [{"id": 4000, "name": "Accesorios", "slug": "accesorios"}]

        products = [
            SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_fuji.id,
                last_imported_run_id=ing_zoca.id,
                external_id="4824",
                sku="FUJI00302",
                category_name="Tablets",
                language_code="es",
                title="Fujitsu Q739 Tablet",
                status="publish",
                product_type="simple",
                price_amount=Decimal("233.00"),
                regular_price_amount=Decimal("259.00"),
                sale_price_amount=Decimal("233.00"),
                currency="EUR",
                stock_status="instock",
                stock_quantity=8,
                permalink="https://zoca.es/producto/fuji00302/",
                is_active=True,
                content_hash="ch-fuji",
                raw_payload={"categories": tab_3110},
                last_seen_at=now,
                source_modified_at=datetime(2026, 10, 22, 7, 53, 49, tzinfo=UTC),
            ),
            SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_peer.id,
                last_imported_run_id=ing_zoca.id,
                external_id="4455",
                sku="PEER001",
                category_name="Tablets",
                language_code="es",
                title="Lenovo Tablet Pro",
                status="publish",
                product_type="simple",
                price_amount=Decimal("319.00"),
                currency="EUR",
                stock_status="instock",
                stock_quantity=4,
                permalink="https://zoca.es/producto/peer001/",
                is_active=True,
                content_hash="ch-peer",
                raw_payload={"categories": tab_3110},
                last_seen_at=now,
                source_modified_at=datetime(2026, 10, 22, 7, 53, 49, tzinfo=UTC),
            ),
            SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_quiet.id,
                last_imported_run_id=ing_zoca.id,
                external_id="4901",
                sku="QUIET001",
                category_name="Tablets",
                language_code="es",
                title="Quiet Instrumented Tab",
                status="publish",
                product_type="simple",
                price_amount=Decimal("180.00"),
                currency="EUR",
                stock_status="instock",
                stock_quantity=3,
                permalink="https://zoca.es/producto/quiet001/",
                is_active=True,
                content_hash="ch-quiet",
                raw_payload={"categories": tab_3110},
                last_seen_at=now,
                source_modified_at=datetime(2026, 10, 22, 7, 53, 49, tzinfo=UTC),
            ),
            SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_unadv.id,
                last_imported_run_id=ing_zoca.id,
                external_id="4902",
                sku="UNADV001",
                category_name="Accesorios",
                language_code="es",
                title="Unadvertised Dock",
                status="publish",
                product_type="simple",
                price_amount=Decimal("45.00"),
                currency="EUR",
                stock_status="outofstock",
                stock_quantity=0,
                permalink="https://zoca.es/producto/unadv001/",
                is_active=True,
                content_hash="ch-unadv",
                raw_payload={"categories": acc_4000},
                last_seen_at=now,
                source_modified_at=datetime(2026, 10, 22, 7, 53, 49, tzinfo=UTC),
            ),
            SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_amb_a.id,
                last_imported_run_id=ing_zoca.id,
                external_id="976",
                sku="SSD480SATA25",
                category_name="Tablets",
                language_code="es",
                title="SSD 480GB Bulk",
                status="publish",
                product_type="simple",
                price_amount=Decimal("55.00"),
                currency="EUR",
                stock_status="outofstock",
                stock_quantity=0,
                permalink="https://zoca.es/producto/ssd480-bulk/",
                is_active=True,
                content_hash="ch-amba",
                raw_payload={"categories": tab_2300},
                last_seen_at=now,
                source_modified_at=datetime(2026, 10, 22, 7, 53, 49, tzinfo=UTC),
            ),
            SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_amb_b.id,
                last_imported_run_id=ing_zoca.id,
                external_id="977",
                sku="SSD480SATA25",
                category_name="Tablets",
                language_code="es",
                title="SSD 480GB Retail",
                status="publish",
                product_type="simple",
                price_amount=Decimal("64.00"),
                currency="EUR",
                stock_status="instock",
                stock_quantity=10,
                permalink="https://zoca.es/producto/ssd480-retail/",
                is_active=True,
                content_hash="ch-ambb",
                raw_payload={"categories": tab_3110},
                last_seen_at=now,
                source_modified_at=datetime(2026, 10, 22, 7, 53, 49, tzinfo=UTC),
            ),
            SourceProductModel(
                source_system_id=demo.id,
                canonical_product_id=c_demo.id,
                external_id="9001",
                sku="DEMO001",
                category_name="Tablets",
                language_code="en",
                title="Demo EU Tablet",
                status="publish",
                product_type="simple",
                price_amount=Decimal("299.00"),
                currency="EUR",
                stock_status="instock",
                permalink="https://demo.eu/product/demo001/",
                is_active=True,
                content_hash="ch-demo",
                raw_payload={},
                last_seen_at=now,
            ),
        ]
        session.add_all(products)
        await session.flush()

        cats_recs: list[tuple[int, tuple[NormalizedProductCategory, ...]]] = []
        for sp in products:
            if sp.source_system_id == zoca.id:
                cats_recs.append(
                    (
                        sp.id,
                        extract_categories_from_payload(
                            category_name=sp.category_name,
                            raw_payload=dict(sp.raw_payload),
                        ),
                    )
                )
        await sync_product_categories_for_records(
            session,
            source_system_id=zoca.id,
            records=cats_recs,
        )

        loc_run = LocalizationSyncRunModel(
            source_system_id=zoca.id,
            snapshot_id="wpml-char",
            snapshot_mode="complete",
            status="succeeded",
            records_total=2,
            records_created=2,
            primary_validated=1,
            started_at=now,
            finished_at=now,
        )
        session.add(loc_run)
        await session.flush()

        sp_fuji = products[0]
        session.add_all(
            [
                SourceProductUrlAliasModel(
                    source_system_id=zoca.id,
                    source_product_id=sp_fuji.id,
                    language_code="en",
                    alias_type="wpml_translation",
                    reference_url="https://zoca.es/en/product/fuji00302/",
                    normalized_path="/en/product/fuji00302/",
                    provenance="wpml_tsv:en",
                    verification_method="wpml_trid_db_snapshot",
                    is_active=True,
                ),
                SourceProductUrlAliasModel(
                    source_system_id=zoca.id,
                    source_product_id=sp_fuji.id,
                    language_code="fr",
                    alias_type="wpml_display_fallback",
                    reference_url="https://zoca.es/fr/produit/fuji00302/",
                    normalized_path="/fr/produit/fuji00302/",
                    provenance="wpml_tsv:fr",
                    verification_method="wpml_display_as_translated_db",
                    is_active=True,
                ),
            ]
        )

    # Setup GSC, GA4 (preferred, legacy, USD), Ads (EUR, USD)
    gsc_repo = SqlAlchemyGscIngestionRepository(db.session_factory)
    await gsc_repo.upsert_property(
        GscPropertyConfig(
            property_code="zoca-gsc",
            display_name="Zoca Search Console",
            site_url="sc-domain:zoca.es",
            canonical_hosts=("zoca.es",),
            snapshot_hosts=("zoca.es",),
            eligible_source_codes=("zoca_woocommerce",),
            search_type=GSC_SEARCH_TYPE_WEB,
            source_kind="gsc_api",
        )
    )

    ga4_repo = SqlAlchemyAnalyticsIngestionRepository(db.session_factory)
    await ga4_repo.upsert_property(
        AnalyticsPropertyConfig(
            property_code="zoca-ga4",
            display_name="Zoca GA4 Preferred",
            time_zone="Europe/Madrid",
            currency_code="EUR",
            eligible_source_codes=("zoca_woocommerce",),
            item_id_strategy="sku_then_external_id",
            source_kind="ga4_data_api",
            ga4_property_id="100000010",
            lifecycle_status="active",
            is_preferred=True,
        )
    )
    await ga4_repo.upsert_property(
        AnalyticsPropertyConfig(
            property_code="zoca-es",
            display_name="Zoca Legacy GA4",
            time_zone="Europe/Madrid",
            currency_code="EUR",
            eligible_source_codes=("zoca_woocommerce",),
            item_id_strategy="sku_then_external_id",
            source_kind="ga4_data_api",
            ga4_property_id="100000020",
            lifecycle_status="legacy",
            is_preferred=False,
        )
    )
    await ga4_repo.upsert_property(
        AnalyticsPropertyConfig(
            property_code="zoca-usd",
            display_name="Zoca USD GA4",
            time_zone="America/New_York",
            currency_code="USD",
            eligible_source_codes=("zoca_woocommerce",),
            item_id_strategy="sku_then_external_id",
            source_kind="ga4_data_api",
            ga4_property_id="999888777",
            lifecycle_status="active",
            is_preferred=False,
        )
    )

    ads_repo = SqlAlchemyAdsIngestionRepository(db.session_factory)
    await ads_repo.upsert_account(
        AdsAccountConfig(
            account_code="zoca-ads",
            customer_id="1234567890",
            display_name="Zoca Ads EUR",
            currency_code="EUR",
            time_zone="Europe/Madrid",
            eligible_source_codes=("zoca_woocommerce",),
            merchant_ids=("100000001",),
            is_preferred=True,
        )
    )
    await ads_repo.upsert_account(
        AdsAccountConfig(
            account_code="zoca-ads-usd",
            customer_id="9241747099",
            display_name="Zoca Ads USD",
            currency_code="USD",
            time_zone="Europe/Madrid",
            eligible_source_codes=("zoca_woocommerce",),
            merchant_ids=("100000001",),
            is_preferred=False,
        )
    )

    async with db.session_factory() as session, session.begin():
        from sqlalchemy import select as sa_select

        p_gsc = (
            await session.scalars(
                sa_select(GscPropertyModel).where(GscPropertyModel.property_code == "zoca-gsc")
            )
        ).one()
        p_ga4 = (
            await session.scalars(
                sa_select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == "zoca-ga4"
                )
            )
        ).one()
        p_leg = (
            await session.scalars(
                sa_select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == "zoca-es"
                )
            )
        ).one()
        p_usd = (
            await session.scalars(
                sa_select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == "zoca-usd"
                )
            )
        ).one()
        a_eur = (
            await session.scalars(
                sa_select(AdsAccountModel).where(AdsAccountModel.account_code == "zoca-ads")
            )
        ).one()
        a_usd = (
            await session.scalars(
                sa_select(AdsAccountModel).where(AdsAccountModel.account_code == "zoca-ads-usd")
            )
        ).one()

        r_gsc = GscImportRunModel(
            gsc_property_id=p_gsc.id,
            report_definition=ACTIVE_GSC_REPORT_DEFINITION,
            fixture_name="gsc:char",
            date_start=date(2026, 11, 1),
            date_end=date(2026, 11, 15),
            search_type=GSC_SEARCH_TYPE_WEB,
            data_state="final",
            status="succeeded",
            records_total=5,
            started_at=now,
            finished_at=now,
        )
        r_ga4 = AnalyticsImportRunModel(
            property_id=p_ga4.id,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
            fixture_name="ga4:pref",
            currency_code="EUR",
            date_start=date(2026, 11, 1),
            date_end=date(2026, 11, 20),
            status="succeeded",
            records_total=5,
            started_at=now,
            finished_at=now,
        )
        r_leg = AnalyticsImportRunModel(
            property_id=p_leg.id,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
            fixture_name="ga4:leg",
            currency_code="EUR",
            date_start=date(2026, 11, 1),
            date_end=date(2026, 11, 20),
            status="succeeded",
            records_total=1,
            started_at=now,
            finished_at=now,
        )
        r_usd = AnalyticsImportRunModel(
            property_id=p_usd.id,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
            fixture_name="ga4:usd",
            currency_code="USD",
            date_start=date(2026, 11, 1),
            date_end=date(2026, 11, 20),
            status="succeeded",
            records_total=1,
            started_at=now,
            finished_at=now,
        )
        r_a_eur = AdsImportRunModel(
            account_id=a_eur.id,
            report_type="product",
            report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
            date_start=date(2026, 11, 1),
            date_end=date(2026, 11, 20),
            currency_code="EUR",
            status="succeeded",
            records_total=5,
            started_at=now,
            finished_at=now,
        )
        r_a_usd = AdsImportRunModel(
            account_id=a_usd.id,
            report_type="product",
            report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
            date_start=date(2026, 11, 1),
            date_end=date(2026, 11, 20),
            currency_code="USD",
            status="succeeded",
            records_total=2,
            started_at=now,
            finished_at=now,
        )
        r_a_camp = AdsImportRunModel(
            account_id=a_eur.id,
            report_type="campaign",
            report_definition=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
            date_start=date(2026, 11, 1),
            date_end=date(2026, 11, 20),
            currency_code="EUR",
            status="succeeded",
            records_total=1,
            started_at=now,
            finished_at=now,
        )
        session.add_all([r_gsc, r_ga4, r_leg, r_usd, r_a_eur, r_a_usd, r_a_camp])
        await session.flush()

        # GSC facts (only through 2026-11-15 so 11-16..11-20 is outside_coverage!)
        for r_date, url, norm_p, clicks, impr, pos in [
            (
                date(2026, 11, 10),
                "https://zoca.es/producto/fuji00302/",
                "/producto/fuji00302/",
                18,
                300,
                Decimal("3.5000"),
            ),
            (
                date(2026, 11, 11),
                "https://zoca.es/fr/produit/fuji00302/",
                "/fr/produit/fuji00302/",
                6,
                120,
                Decimal("6.0000"),
            ),
            (
                date(2026, 11, 10),
                "https://zoca.es/producto/peer001/",
                "/producto/peer001/",
                10,
                200,
                Decimal("5.0000"),
            ),
            (
                date(2026, 11, 10),
                "https://zoca.es/producto/quiet001/",
                "/producto/quiet001/",
                0,
                40,
                Decimal("15.0000"),
            ),
            (
                date(2026, 11, 12),
                "https://zoca.es/producto/ssd480-retail/",
                "/producto/ssd480-retail/",
                2,
                50,
                Decimal("9.0000"),
            ),
        ]:
            session.add(
                GscPageDailyFactModel(
                    gsc_property_id=p_gsc.id,
                    last_import_run_id=r_gsc.id,
                    report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                    report_date=r_date,
                    search_type=GSC_SEARCH_TYPE_WEB,
                    raw_page_url=url,
                    normalized_path=norm_p,
                    clicks=clicks,
                    impressions=impr,
                    reported_position=pos,
                    position_impressions_sum=pos * Decimal(impr),
                    content_hash=compute_gsc_fact_content_hash(
                        report_date=r_date,
                        search_type=GSC_SEARCH_TYPE_WEB,
                        raw_page_url=url,
                        clicks=clicks,
                        impressions=impr,
                        reported_position=pos,
                    ),
                )
            )

        # GA4 preferred (instrumented: FUJI00302 purchases > 0; QUIET001 observed 0)
        for prop_m, run_m, r_date, iid, cur, vw, atc, pur, rev in [
            (
                p_ga4,
                r_ga4,
                date(2026, 11, 10),
                "FUJI00302",
                "EUR",
                90,
                10,
                3,
                Decimal("699.00"),
            ),
            (
                p_ga4,
                r_ga4,
                date(2026, 11, 18),
                "FUJI00302",
                "EUR",
                40,
                4,
                1,
                Decimal("233.00"),
            ),
            (
                p_ga4,
                r_ga4,
                date(2026, 11, 10),
                "PEER001",
                "EUR",
                50,
                5,
                2,
                Decimal("638.00"),
            ),
            (
                p_ga4,
                r_ga4,
                date(2026, 11, 12),
                "QUIET001",
                "EUR",
                25,
                2,
                0,
                Decimal("0.00"),
            ),
            (
                p_ga4,
                r_ga4,
                date(2026, 11, 12),
                "SSD480SATA25",
                "EUR",
                30,
                1,
                0,
                Decimal("0.00"),
            ),
            # Legacy zoca-es (lifetime views > 0, lifetime purchases == 0 -> withheld)
            (
                p_leg,
                r_leg,
                date(2026, 11, 10),
                "FUJI00302",
                "EUR",
                60,
                2,
                0,
                Decimal("0.00"),
            ),
            # USD GA4 (currency mismatch)
            (
                p_usd,
                r_usd,
                date(2026, 11, 10),
                "FUJI00302",
                "USD",
                30,
                3,
                1,
                Decimal("250.00"),
            ),
        ]:
            session.add(
                Ga4ItemDailyFactModel(
                    property_id=prop_m.id,
                    last_import_run_id=run_m.id,
                    report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                    report_date=r_date,
                    item_id=iid,
                    item_variant=None,
                    normalized_item_variant="",
                    currency_code=cur,
                    items_viewed=vw,
                    items_added_to_cart=atc,
                    items_purchased=pur,
                    item_revenue=rev,
                    content_hash=compute_ga4_fact_content_hash(
                        report_date=r_date,
                        item_id=iid,
                        normalized_item_variant="",
                        currency_code=cur,
                        items_viewed=vw,
                        items_added_to_cart=atc,
                        items_purchased=pur,
                        item_revenue=rev,
                    ),
                )
            )

        # Google Ads product facts (EUR + USD)
        session.add(
            AdsCampaignDailyFactModel(
                account_id=a_eur.id,
                last_import_run_id=r_a_camp.id,
                report_definition=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
                report_date=date(2026, 11, 10),
                campaign_id="camp-1",
                campaign_name="RDG_PM_Shopping",
                campaign_status="ENABLED",
                advertising_channel_type="PERFORMANCE_MAX",
                currency_code="EUR",
                impressions=12000,
                clicks=200,
                cost_micros=150_000_000,
                conversions=Decimal("5.000000"),
                conversions_value=Decimal("900.000000"),
                content_hash="camp-char-1",
            )
        )
        ads_rows = [
            (
                a_eur,
                r_a_eur,
                "EUR",
                AdsProductReportRow(
                    report_date=date(2026, 11, 10),
                    campaign_id="camp-1",
                    campaign_name="RDG_PM_Shopping",
                    advertising_channel_type="PERFORMANCE_MAX",
                    merchant_id="100000001",
                    raw_product_item_id="FUJI00302",
                    raw_product_language="languageConstants/1003",
                    raw_feed_label="ES",
                    impressions=5000,
                    clicks=100,
                    cost_micros=50_000_000,
                    conversions=Decimal("2.500000"),
                    conversions_value=Decimal("500.000000"),
                ),
            ),
            (
                a_eur,
                r_a_eur,
                "EUR",
                AdsProductReportRow(
                    report_date=date(2026, 11, 18),
                    campaign_id="camp-1",
                    campaign_name="RDG_PM_Shopping",
                    advertising_channel_type="PERFORMANCE_MAX",
                    merchant_id="100000001",
                    raw_product_item_id="FUJI00302",
                    raw_product_language="languageConstants/1014",
                    raw_feed_label="PT",
                    impressions=1000,
                    clicks=20,
                    cost_micros=10_000_000,
                    conversions=Decimal("0.000000"),
                    conversions_value=Decimal("0.000000"),
                ),
            ),
            (
                a_eur,
                r_a_eur,
                "EUR",
                AdsProductReportRow(
                    report_date=date(2026, 11, 10),
                    campaign_id="camp-1",
                    campaign_name="RDG_PM_Shopping",
                    advertising_channel_type="PERFORMANCE_MAX",
                    merchant_id="100000001",
                    raw_product_item_id="PEER001",
                    raw_product_language="languageConstants/1003",
                    raw_feed_label="ES",
                    impressions=2000,
                    clicks=40,
                    cost_micros=25_000_000,
                    conversions=Decimal("1.000000"),
                    conversions_value=Decimal("250.000000"),
                ),
            ),
            (
                a_eur,
                r_a_eur,
                "EUR",
                AdsProductReportRow(
                    report_date=date(2026, 11, 12),
                    campaign_id="camp-1",
                    campaign_name="RDG_PM_Shopping",
                    advertising_channel_type="PERFORMANCE_MAX",
                    merchant_id="100000001",
                    raw_product_item_id="SSD480SATA25",
                    raw_product_language="languageConstants/1003",
                    raw_feed_label="ES",
                    impressions=800,
                    clicks=15,
                    cost_micros=5_000_000,
                    conversions=Decimal("0.000000"),
                    conversions_value=Decimal("0.000000"),
                ),
            ),
            (
                a_eur,
                r_a_eur,
                "EUR",
                AdsProductReportRow(
                    report_date=date(2026, 11, 12),
                    campaign_id="camp-1",
                    campaign_name="RDG_PM_Shopping",
                    advertising_channel_type="PERFORMANCE_MAX",
                    merchant_id="100000001",
                    raw_product_item_id="UNKNOWN-SKU-999",
                    raw_product_language="languageConstants/1003",
                    raw_feed_label="ES",
                    impressions=400,
                    clicks=8,
                    cost_micros=2_000_000,
                    conversions=Decimal("0.000000"),
                    conversions_value=Decimal("0.000000"),
                ),
            ),
            (
                a_usd,
                r_a_usd,
                "USD",
                AdsProductReportRow(
                    report_date=date(2026, 11, 10),
                    campaign_id="camp-u",
                    campaign_name="USD_Shopping",
                    advertising_channel_type="PERFORMANCE_MAX",
                    merchant_id="100000001",
                    raw_product_item_id="FUJI00302",
                    raw_product_language="languageConstants/1003",
                    raw_feed_label="ES",
                    impressions=300,
                    clicks=9,
                    cost_micros=8_000_000,
                    conversions=Decimal("1.000000"),
                    conversions_value=Decimal("90.000000"),
                ),
            ),
        ]
        for acct_m, run_m, cur, pr in ads_rows:
            _, norm_lang = normalize_ads_product_language(pr.raw_product_language)
            _, norm_lbl = normalize_ads_feed_label(pr.raw_feed_label)
            norm_item = (pr.raw_product_item_id or "").strip()
            session.add(
                AdsProductDailyFactModel(
                    account_id=acct_m.id,
                    last_import_run_id=run_m.id,
                    report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                    report_date=pr.report_date,
                    campaign_id=pr.campaign_id,
                    campaign_name=pr.campaign_name,
                    advertising_channel_type=pr.advertising_channel_type,
                    merchant_id=pr.merchant_id,
                    product_item_id=norm_item,
                    raw_product_item_id=pr.raw_product_item_id,
                    normalized_sku=normalize_ads_sku(pr.raw_product_item_id),
                    product_language=norm_lang,
                    raw_product_language=pr.raw_product_language,
                    product_feed_label=norm_lbl,
                    raw_feed_label=pr.raw_feed_label,
                    currency_code=cur,
                    impressions=pr.impressions,
                    clicks=pr.clicks,
                    cost_micros=pr.cost_micros,
                    conversions=pr.conversions,
                    conversions_value=pr.conversions_value,
                    content_hash=compute_ads_product_content_hash(
                        report_date=pr.report_date,
                        campaign_id=pr.campaign_id,
                        campaign_name=pr.campaign_name,
                        advertising_channel_type=pr.advertising_channel_type,
                        merchant_id=pr.merchant_id,
                        product_item_id=norm_item,
                        product_language=norm_lang,
                        product_feed_label=norm_lbl,
                        currency_code=cur,
                        impressions=pr.impressions,
                        clicks=pr.clicks,
                        cost_micros=pr.cost_micros,
                        conversions=pr.conversions,
                        conversions_value=pr.conversions_value,
                    ),
                )
            )

    return {
        "canon": {
            "fuji": c_fuji.id,
            "peer": c_peer.id,
            "quiet": c_quiet.id,
            "unadv": c_unadv.id,
            "amb_a": c_amb_a.id,
            "amb_b": c_amb_b.id,
            "demo": c_demo.id,
        },
        "sp": {
            "fuji": products[0].id,
            "peer": products[1].id,
            "quiet": products[2].id,
            "unadv": products[3].id,
            "amb_a": products[4].id,
            "amb_b": products[5].id,
            "demo": products[6].id,
        },
        "meta": {"loc_run_id": loc_run.id},
    }


def _normalize_payload(
    obj: object,
    canon_rev: dict[int, str],
    sp_rev: dict[int, str],
    loc_run_id: int,
) -> object:
    """Replace DB sequence IDs with deterministic symbolic tokens for golden comparison."""
    if isinstance(obj, dict):
        obj_map = cast(dict[str, object], obj)
        out: dict[str, object] = {}
        for k, v in obj_map.items():
            if k == "canonical_product_id" and isinstance(v, int):
                out[k] = canon_rev.get(v, v)
            elif k == "source_product_id" and isinstance(v, int):
                out[k] = sp_rev.get(v, v)
            elif k == "localization_snapshot_id" and isinstance(v, int) and v == loc_run_id:
                out[k] = "<loc_run:wpml-char>"
            else:
                out[k] = _normalize_payload(v, canon_rev, sp_rev, loc_run_id)
        return out
    if isinstance(obj, list):
        items = cast(list[object], obj)
        return [_normalize_payload(x, canon_rev, sp_rev, loc_run_id) for x in items]
    return obj


async def _collect_scenarios(
    ac: AsyncClient,
    ids: dict[str, dict[str, int]],
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, object]:
    hdrs = headers or {}
    c = ids["canon"]
    common_params = {
        "source_code": "zoca_woocommerce",
        "gsc_property_code": "zoca-gsc",
        "ga4_property_code": "zoca-ga4",
        "ads_account_code": "zoca-ads",
        "date_from": "2026-11-01",
        "date_to": "2026-11-20",
    }

    r_ctx = await ac.get(
        "/api/v1/intelligence/context",
        params={"source_code": "zoca_woocommerce"},
        headers=hdrs,
    )
    assert r_ctx.status_code == 200

    r_exp = await ac.get(
        "/api/v1/intelligence/products",
        params={**common_params, "sort_by": "ads_cost", "sort_dir": "desc", "page_size": 25},
        headers=hdrs,
    )
    assert r_exp.status_code == 200

    r_exp_cat = await ac.get(
        "/api/v1/intelligence/products",
        params={**common_params, "external_category_id": "3110", "sort_by": "title"},
        headers=hdrs,
    )
    assert r_exp_cat.status_code == 200

    r_det = await ac.get(
        f"/api/v1/intelligence/products/{c['fuji']}",
        params={"source_code": "zoca_woocommerce"},
        headers=hdrs,
    )
    assert r_det.status_code == 200

    r_perf = await ac.get(
        f"/api/v1/intelligence/products/{c['fuji']}/performance",
        params=common_params,
        headers=hdrs,
    )
    assert r_perf.status_code == 200

    r_perf_quiet = await ac.get(
        f"/api/v1/intelligence/products/{c['quiet']}/performance",
        params=common_params,
        headers=hdrs,
    )
    assert r_perf_quiet.status_code == 200

    r_perf_legacy = await ac.get(
        f"/api/v1/intelligence/products/{c['fuji']}/performance",
        params={
            "source_code": "zoca_woocommerce",
            "gsc_property_code": "zoca-gsc",
            "ga4_property_code": "zoca-es",
            "ads_account_code": "zoca-ads",
            "date_from": "2026-11-01",
            "date_to": "2026-11-20",
        },
        headers=hdrs,
    )
    assert r_perf_legacy.status_code == 200

    r_perf_usd = await ac.get(
        f"/api/v1/intelligence/products/{c['fuji']}/performance",
        params={
            "source_code": "zoca_woocommerce",
            "gsc_property_code": "zoca-gsc",
            "ga4_property_code": "zoca-usd",
            "ads_account_code": "zoca-ads-usd",
            "date_from": "2026-11-01",
            "date_to": "2026-11-20",
        },
        headers=hdrs,
    )
    assert r_perf_usd.status_code == 200

    r_cmp_prod = await ac.post(
        "/api/v1/intelligence/comparisons/products",
        json={
            **common_params,
            "targets": [
                {"canonical_product_id": c["fuji"]},
                {"canonical_product_id": c["peer"]},
                {"canonical_product_id": c["amb_a"]},
            ],
            "include_previous_period": True,
        },
        headers=hdrs,
    )
    assert r_cmp_prod.status_code == 200

    r_cmp_usd = await ac.post(
        "/api/v1/intelligence/comparisons/products",
        json={
            "source_code": "zoca_woocommerce",
            "gsc_property_code": "zoca-gsc",
            "ga4_property_code": "zoca-usd",
            "ads_account_code": "zoca-ads-usd",
            "date_from": "2026-11-01",
            "date_to": "2026-11-20",
            "targets": [
                {"canonical_product_id": c["fuji"]},
                {"canonical_product_id": c["peer"]},
            ],
            "include_previous_period": False,
        },
        headers=hdrs,
    )
    assert r_cmp_usd.status_code == 200

    r_cmp_per = await ac.post(
        "/api/v1/intelligence/comparisons/periods",
        json={
            **common_params,
            "targets": [{"canonical_product_id": c["fuji"]}],
        },
        headers=hdrs,
    )
    assert r_cmp_per.status_code == 200

    r_coh_cat = await ac.post(
        "/api/v1/intelligence/comparisons/cohort",
        json={
            **common_params,
            "target": {"canonical_product_id": c["fuji"]},
            "cohort_type": "same_category",
            "filters": {"external_category_id": "3110"},
            "exclude_target": True,
        },
        headers=hdrs,
    )
    assert r_coh_cat.status_code == 200

    r_coh_full = await ac.post(
        "/api/v1/intelligence/comparisons/cohort",
        json={
            **common_params,
            "target": {"canonical_product_id": c["fuji"]},
            "cohort_type": "filtered_catalog",
            "filters": {},
            "exclude_target": True,
        },
        headers=hdrs,
    )
    assert r_coh_full.status_code == 200

    canon_rev = {v: f"<canon:{k}>" for k, v in ids["canon"].items()}
    sp_rev = {v: f"<sp:{k}>" for k, v in ids["sp"].items()}
    loc_run_id = ids["meta"]["loc_run_id"]
    raw_bundle: dict[str, object] = {
        "1_context": r_ctx.json(),
        "2_explorer_ads_sort": r_exp.json(),
        "3_explorer_cat_3110": r_exp_cat.json(),
        "4_product_detail": r_det.json(),
        "5_product_perf_pref": r_perf.json(),
        "6_product_perf_quiet_zero": r_perf_quiet.json(),
        "7_product_perf_legacy_ga4": r_perf_legacy.json(),
        "8_product_perf_usd_incompatible": r_perf_usd.json(),
        "9_compare_products_prev": r_cmp_prod.json(),
        "10_compare_products_usd": r_cmp_usd.json(),
        "11_compare_periods_partial": r_cmp_per.json(),
        "12_cohort_category_3110": r_coh_cat.json(),
        "13_cohort_full_catalog": r_coh_full.json(),
    }
    return cast(dict[str, object], _normalize_payload(raw_bundle, canon_rev, sp_rev, loc_run_id))


@pytest.mark.asyncio
async def test_phase_62b_behavioral_equivalence_and_scoped_principal(client: AsyncClient) -> None:
    db = DatabaseManager(get_settings().database_url)
    try:
        ids = await _seed_char_fixture(db)
    finally:
        await db.dispose()

    actual = await _collect_scenarios(client, ids)

    if os.environ.get("PIP_RECORD_62B_GOLDEN") == "1":
        GOLDEN_PATH.write_text(
            json.dumps(actual, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    assert GOLDEN_PATH.exists(), f"Missing frozen baseline fixture {GOLDEN_PATH}"
    expected = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    assert actual == expected

    # Also verify restricted PrincipalContext yields identical Zoca payloads & blocks cross-store
    tokens_json = json.dumps(
        [
            {
                "token": "char-zoca-token",
                "principal_id": "char-analyst",
                "role": "scoped_analyst",
                "allowed_source_codes": ["zoca_woocommerce"],
                "allowed_gsc_properties": ["zoca-gsc"],
                "allowed_ga4_properties": ["zoca-ga4"],
                "allowed_ads_accounts": ["zoca-ads"],
                "allow_all_scopes": False,
            }
        ]
    )
    prev_mode = os.environ.get("AUTH_MODE")
    prev_toks = os.environ.get("API_AUTH_TOKENS_JSON")
    os.environ["AUTH_MODE"] = "token"
    os.environ["API_AUTH_TOKENS_JSON"] = tokens_json
    get_settings.cache_clear()
    try:
        scoped_app = create_app()
        async with scoped_app.router.lifespan_context(scoped_app):
            transport = ASGITransport(app=scoped_app)
            async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
                hdrs = {"Authorization": "Bearer char-zoca-token"}
                scoped_exp = await ac.get(
                    "/api/v1/intelligence/products",
                    params={
                        "source_code": "zoca_woocommerce",
                        "gsc_property_code": "zoca-gsc",
                        "ga4_property_code": "zoca-ga4",
                        "ads_account_code": "zoca-ads",
                        "date_from": "2026-11-01",
                        "date_to": "2026-11-20",
                        "sort_by": "ads_cost",
                        "sort_dir": "desc",
                        "page_size": 25,
                    },
                    headers=hdrs,
                )
                assert scoped_exp.status_code == 200
                canon_rev = {v: f"<canon:{k}>" for k, v in ids["canon"].items()}
                sp_rev = {v: f"<sp:{k}>" for k, v in ids["sp"].items()}
                norm_scoped = _normalize_payload(
                    scoped_exp.json(), canon_rev, sp_rev, ids["meta"]["loc_run_id"]
                )
                assert norm_scoped == expected["2_explorer_ads_sort"]

                denied_store = await ac.get(
                    "/api/v1/intelligence/products",
                    params={
                        "source_code": "woocommerce_demo_eu",
                        "date_from": "2026-11-01",
                        "date_to": "2026-11-20",
                    },
                    headers=hdrs,
                )
                assert denied_store.status_code == 403

                denied_legacy = await ac.get(
                    f"/api/v1/intelligence/products/{ids['canon']['fuji']}/performance",
                    params={
                        "source_code": "zoca_woocommerce",
                        "ga4_property_code": "zoca-es",
                        "date_from": "2026-11-01",
                        "date_to": "2026-11-20",
                    },
                    headers=hdrs,
                )
                assert denied_legacy.status_code == 403
    finally:
        if prev_mode is None:
            os.environ.pop("AUTH_MODE", None)
        else:
            os.environ["AUTH_MODE"] = prev_mode
        if prev_toks is None:
            os.environ.pop("API_AUTH_TOKENS_JSON", None)
        else:
            os.environ["API_AUTH_TOKENS_JSON"] = prev_toks
        get_settings.cache_clear()
