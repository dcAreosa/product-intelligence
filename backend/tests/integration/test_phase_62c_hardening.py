"""Integration tests for Phase 6.2C SKU history integrity, normalization, and store hosts."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, select

from product_intelligence.application.ads_queries import AdsQueryService
from product_intelligence.application.analytics_queries import AnalyticsQueryService
from product_intelligence.application.localization_sync import LocalizationSyncService
from product_intelligence.application.product_ingestion import ProductIngestionService
from product_intelligence.domain.ads import (
    ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
    AdsAccountConfig,
    AdsProductReportRow,
    compute_ads_product_content_hash,
    normalize_ads_sku,
)
from product_intelligence.domain.analytics import (
    ACTIVE_GA4_REPORT_DEFINITION,
    AnalyticsPropertyConfig,
    compute_ga4_fact_content_hash,
)
from product_intelligence.domain.auth import PrincipalContext
from product_intelligence.domain.gsc import (
    GSC_SEARCH_TYPE_WEB,
    GscPropertyConfig,
)
from product_intelligence.domain.products import (
    NormalizedProductInput,
    SourceDescriptor,
    compute_product_content_hash,
)
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.ads_repository import (
    SqlAlchemyAdsIngestionRepository,
    SqlAlchemyAdsQueryRepository,
)
from product_intelligence.infrastructure.db.analytics_repository import (
    SqlAlchemyAnalyticsIngestionRepository,
    SqlAlchemyAnalyticsQueryRepository,
)
from product_intelligence.infrastructure.db.gsc_repository import SqlAlchemyGscIngestionRepository
from product_intelligence.infrastructure.db.localization_repository import (
    SqlAlchemyLocalizationSyncRepository,
)
from product_intelligence.infrastructure.db.models import (
    AdsAccountModel,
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
    SourceProductIdentifierHistoryModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.product_repository import (
    SqlAlchemyProductIngestionRepository,
)
from product_intelligence.infrastructure.db.session import DatabaseManager
from product_intelligence.main import create_app


def _make_woo_item(
    ext_id: str,
    *,
    sku: str | None,
    title: str,
    permalink: str | None = None,
    price: str = "100.00",
    is_active: bool = True,
) -> dict[str, object]:
    return {
        "external_id": ext_id,
        "sku": sku,
        "title": title,
        "status": "publish",
        "product_type": "simple",
        "price_amount": price,
        "currency": "EUR",
        "stock_status": "instock",
        "category_name": "Hardware",
        "permalink": permalink,
        "is_active": is_active,
    }


def _norm_simple(ext_id: str, sku: str | None, title: str) -> NormalizedProductInput:
    content_hash = compute_product_content_hash(
        sku=sku,
        title=title,
        status="publish",
        product_type="simple",
        price_amount=Decimal("100.00"),
        currency="EUR",
        stock_status="instock",
        category_name="Hardware",
        permalink=None,
    )
    return NormalizedProductInput(
        external_id=ext_id,
        sku=sku,
        title=title,
        status="publish",
        product_type="simple",
        price_amount=Decimal("100.00"),
        currency="EUR",
        stock_status="instock",
        category_name="Hardware",
        permalink=None,
        content_hash=content_hash,
        raw_payload={"id": ext_id, "sku": sku},
        language_code="es",
    )


@pytest.fixture
async def clean_62c_env() -> AsyncIterator[tuple[DatabaseManager, str, str]]:
    settings = get_settings()
    db_manager = DatabaseManager(settings.database_url)
    suffix = uuid.uuid4().hex[:8]
    store_code = f"store_62c_{suffix}"
    store_b_code = f"store_b_62c_{suffix}"
    ga4_code = f"ga4_62c_{suffix}"
    ads_code = f"ads_62c_{suffix}"

    try:
        yield db_manager, store_code, store_b_code
    finally:
        async with db_manager.session_factory() as session, session.begin():
            src_ids = list(
                (
                    await session.scalars(
                        select(SourceSystemModel.id).where(
                            SourceSystemModel.code.in_([store_code, store_b_code])
                        )
                    )
                ).all()
            )
            if src_ids:
                canon_ids = list(
                    (
                        await session.scalars(
                            select(SourceProductModel.canonical_product_id).where(
                                SourceProductModel.source_system_id.in_(src_ids)
                            )
                        )
                    ).all()
                )
                await session.execute(
                    delete(SourceProductUrlAliasModel).where(
                        SourceProductUrlAliasModel.source_system_id.in_(src_ids)
                    )
                )
                await session.execute(
                    delete(LocalizationSyncRunModel).where(
                        LocalizationSyncRunModel.source_system_id.in_(src_ids)
                    )
                )
                await session.execute(
                    delete(SourceProductIdentifierHistoryModel).where(
                        SourceProductIdentifierHistoryModel.source_system_id.in_(src_ids)
                    )
                )
                await session.execute(
                    delete(SourceProductModel).where(
                        SourceProductModel.source_system_id.in_(src_ids)
                    )
                )
                if canon_ids:
                    await session.execute(
                        delete(CanonicalProductModel).where(CanonicalProductModel.id.in_(canon_ids))
                    )
                await session.execute(
                    delete(IngestionRunModel).where(IngestionRunModel.source_system_id.in_(src_ids))
                )
                await session.execute(
                    delete(SourceSystemModel).where(SourceSystemModel.id.in_(src_ids))
                )

            prop_ids = list(
                (
                    await session.scalars(
                        select(AnalyticsPropertyModel.id).where(
                            AnalyticsPropertyModel.property_code == ga4_code
                        )
                    )
                ).all()
            )
            if prop_ids:
                await session.execute(
                    delete(Ga4ItemDailyFactModel).where(
                        Ga4ItemDailyFactModel.property_id.in_(prop_ids)
                    )
                )
                await session.execute(
                    delete(AnalyticsImportRunModel).where(
                        AnalyticsImportRunModel.property_id.in_(prop_ids)
                    )
                )
                await session.execute(
                    delete(AnalyticsPropertyModel).where(AnalyticsPropertyModel.id.in_(prop_ids))
                )

            ads_ids = list(
                (
                    await session.scalars(
                        select(AdsAccountModel.id).where(AdsAccountModel.account_code == ads_code)
                    )
                ).all()
            )
            if ads_ids:
                await session.execute(
                    delete(AdsProductDailyFactModel).where(
                        AdsProductDailyFactModel.account_id.in_(ads_ids)
                    )
                )
                await session.execute(
                    delete(AdsImportRunModel).where(AdsImportRunModel.account_id.in_(ads_ids))
                )
                await session.execute(
                    delete(AdsAccountModel).where(AdsAccountModel.id.in_(ads_ids))
                )

            gsc_ids = list(
                (
                    await session.scalars(
                        select(GscPropertyModel.id).where(
                            GscPropertyModel.property_code == f"gsc_62c_{suffix}"
                        )
                    )
                ).all()
            )
            if gsc_ids:
                await session.execute(
                    delete(GscPageDailyFactModel).where(
                        GscPageDailyFactModel.gsc_property_id.in_(gsc_ids)
                    )
                )
                await session.execute(
                    delete(GscImportRunModel).where(GscImportRunModel.gsc_property_id.in_(gsc_ids))
                )
                await session.execute(
                    delete(GscPropertyModel).where(GscPropertyModel.id.in_(gsc_ids))
                )
        await db_manager.dispose()


@pytest.mark.asyncio
async def test_identifier_history_protects_against_sku_swap_reuse_clear_and_case_change(
    clean_62c_env: tuple[DatabaseManager, str, str],
) -> None:
    db_manager, store_code, _ = clean_62c_env
    suffix = store_code.rsplit("_", 1)[-1]
    ga4_code = f"ga4_62c_{suffix}"
    ads_code = f"ads_62c_{suffix}"

    ing_repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    ga4_ing = SqlAlchemyAnalyticsIngestionRepository(db_manager.session_factory)
    ga4_query = AnalyticsQueryService(
        SqlAlchemyAnalyticsQueryRepository(db_manager.session_factory)
    )
    ads_ing = SqlAlchemyAdsIngestionRepository(db_manager.session_factory)
    ads_query = AdsQueryService(SqlAlchemyAdsQueryRepository(db_manager.session_factory))

    src_desc = SourceDescriptor(
        code=store_code,
        name="Store 62C",
        source_type="woocommerce",
        canonical_hosts=(f"{store_code}.example",),
        local_hosts=(f"{store_code}.ddev.site",),
    )

    # 1. Initial import with 6 products exercising change, swap, clear, case-change, deletion reuse
    v1_items = [
        _norm_simple("p-change", "CHG-OLD", "Changer Product"),
        _norm_simple("p-swap-1", "SWAP-A", "Swap Product 1"),
        _norm_simple("p-swap-2", "SWAP-B", "Swap Product 2"),
        _norm_simple("p-clear", "CLR-1", "Clear Reintro Product"),
        _norm_simple("p-case", "CaseSku-1", "Case Change Product"),
        _norm_simple("p-old-del", "REUSE-1", "Soon Deactivated Product"),
    ]
    s1 = await ing_repo.import_batch(src_desc, "v1.json", v1_items, complete_scope=("simple", "es"))
    assert s1.records_created == 6
    assert s1.identifier_conflicts == 0

    # Register GA4 & Ads properties + record historical observations BEFORE catalog mutation
    await ga4_ing.upsert_property(
        AnalyticsPropertyConfig(
            property_code=ga4_code,
            display_name="GA4 62C",
            time_zone="Europe/Madrid",
            currency_code="EUR",
            eligible_source_codes=(store_code,),
            item_id_strategy="sku",
            source_kind="synthetic",
            is_preferred=True,
        )
    )
    await ads_ing.upsert_account(
        AdsAccountConfig(
            account_code=ads_code,
            customer_id=f"99{int(suffix[:6], 16) % 10000000:07d}",
            display_name="Ads 62C",
            currency_code="EUR",
            time_zone="Europe/Madrid",
            eligible_source_codes=(store_code,),
            merchant_ids=("m1",),
            source_kind="synthetic",
            is_preferred=True,
        )
    )

    d_hist = date(2026, 10, 10)
    now = datetime.now(UTC)
    ads_skus = ("chg-old", "swap-a", "swap-b", "reuse-1", "clr-1", "casesku-1")
    async with db_manager.session_factory() as session, session.begin():
        prop_model = await session.scalar(
            select(AnalyticsPropertyModel).where(AnalyticsPropertyModel.property_code == ga4_code)
        )
        assert prop_model is not None
        ga4_run = AnalyticsImportRunModel(
            property_id=prop_model.id,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
            fixture_name="ga4_hist.json",
            currency_code="EUR",
            date_start=d_hist,
            date_end=d_hist,
            status="succeeded",
            records_total=6,
            records_created=6,
            started_at=now,
            finished_at=now,
        )
        session.add(ga4_run)
        await session.flush()

        for item_sku in ("CHG-OLD", "SWAP-A", "SWAP-B", "REUSE-1", "CLR-1", "CaseSku-1"):
            session.add(
                Ga4ItemDailyFactModel(
                    property_id=prop_model.id,
                    last_import_run_id=ga4_run.id,
                    report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                    report_date=d_hist,
                    item_id=item_sku,
                    item_variant=None,
                    normalized_item_variant="",
                    currency_code="EUR",
                    items_viewed=50,
                    items_added_to_cart=5,
                    items_purchased=2,
                    item_revenue=Decimal("200.00"),
                    content_hash=compute_ga4_fact_content_hash(
                        report_date=d_hist,
                        item_id=item_sku,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=50,
                        items_added_to_cart=5,
                        items_purchased=2,
                        item_revenue=Decimal("200.00"),
                    ),
                )
            )

        acc_model = await session.scalar(
            select(AdsAccountModel).where(AdsAccountModel.account_code == ads_code)
        )
        assert acc_model is not None
        ads_run = AdsImportRunModel(
            account_id=acc_model.id,
            report_type="product",
            report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
            date_start=d_hist,
            date_end=d_hist,
            currency_code="EUR",
            status="succeeded",
            records_total=len(ads_skus),
            records_created=len(ads_skus),
            started_at=now,
            finished_at=now,
        )
        session.add(ads_run)
        await session.flush()

        for raw_sku in ads_skus:
            pr = AdsProductReportRow(
                report_date=d_hist,
                campaign_id="c1",
                campaign_name="Shopping",
                advertising_channel_type="SHOPPING",
                merchant_id="m1",
                raw_product_item_id=raw_sku,
                raw_product_language=None,
                raw_feed_label=None,
                impressions=1000,
                clicks=50,
                cost_micros=25_000_000,
                conversions=Decimal("2.000000"),
                conversions_value=Decimal("200.000000"),
            )
            session.add(
                AdsProductDailyFactModel(
                    account_id=acc_model.id,
                    last_import_run_id=ads_run.id,
                    report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                    report_date=pr.report_date,
                    campaign_id=pr.campaign_id,
                    campaign_name=pr.campaign_name,
                    advertising_channel_type=pr.advertising_channel_type,
                    merchant_id=pr.merchant_id,
                    product_item_id=raw_sku,
                    raw_product_item_id=pr.raw_product_item_id,
                    normalized_sku=normalize_ads_sku(pr.raw_product_item_id),
                    product_language="",
                    raw_product_language=None,
                    product_feed_label="",
                    raw_feed_label=None,
                    currency_code="EUR",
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
                        product_item_id=raw_sku,
                        product_language="",
                        product_feed_label="",
                        currency_code="EUR",
                        impressions=pr.impressions,
                        clicks=pr.clicks,
                        cost_micros=pr.cost_micros,
                        conversions=pr.conversions,
                        conversions_value=pr.conversions_value,
                    ),
                )
            )

    # 2. Mutate catalog:
    # - p-change: CHG-OLD -> CHG-NEW (no reuse)
    # - p-swap-1 & p-swap-2 swap SWAP-A <-> SWAP-B
    # - p-clear: CLR-1 -> None (blanked)
    # - p-case: CaseSku-1 -> casesku-1 (case-only change)
    # - p-old-del deactivated via complete_scope, while p-new-reuse claims REUSE-1 in v3
    v2_items = [
        _norm_simple("p-change", "CHG-NEW", "Changer Product"),
        _norm_simple("p-swap-1", "SWAP-B", "Swap Product 1"),
        _norm_simple("p-swap-2", "SWAP-A", "Swap Product 2"),
        _norm_simple("p-clear", None, "Clear Reintro Product"),
        _norm_simple("p-case", "casesku-1", "Case Change Product"),
    ]
    s2 = await ing_repo.import_batch(src_desc, "v2.json", v2_items, complete_scope=("simple", "es"))
    assert s2.records_deactivated == 1
    assert s2.identifier_conflicts >= 1

    v3_items = [
        _norm_simple("p-change", "CHG-NEW", "Changer Product"),
        _norm_simple("p-swap-1", "SWAP-B", "Swap Product 1"),
        _norm_simple("p-swap-2", "SWAP-A", "Swap Product 2"),
        _norm_simple("p-clear", "CLR-1", "Clear Reintro Product"),
        _norm_simple("p-case", "casesku-1", "Case Change Product"),
        _norm_simple("p-new-reuse", "REUSE-1", "New Product Reusing Old SKU"),
    ]
    s3 = await ing_repo.import_batch(src_desc, "v3.json", v3_items, complete_scope=("simple", "es"))
    assert s3.identifier_conflicts >= 1

    # Inspect identifier history audit trail
    async with db_manager.session_factory() as session:
        src_id = await session.scalar(
            select(SourceSystemModel.id).where(SourceSystemModel.code == store_code)
        )
        assert src_id is not None
        hist_rows = (
            await session.scalars(
                select(SourceProductIdentifierHistoryModel)
                .where(SourceProductIdentifierHistoryModel.source_system_id == src_id)
                .order_by(SourceProductIdentifierHistoryModel.id.asc())
            )
        ).all()
        by_ext: dict[str, list[SourceProductIdentifierHistoryModel]] = {}
        for h in hist_rows:
            by_ext.setdefault(h.external_id, []).append(h)

        assert [h.change_kind for h in by_ext["p-change"]] == ["initial", "sku_changed"]
        assert [h.change_kind for h in by_ext["p-clear"]] == [
            "initial",
            "sku_cleared",
            "sku_changed",
        ]
        assert by_ext["p-clear"][-1].conflict_status == "none"
        assert [h.change_kind for h in by_ext["p-case"]] == ["initial", "case_changed"]
        assert by_ext["p-case"][1].conflict_status == "none"
        assert any(h.conflict_status == "sku_swap" for h in by_ext["p-swap-1"] + by_ext["p-swap-2"])
        assert [h.change_kind for h in by_ext["p-old-del"]] == ["initial", "deactivated"]
        assert by_ext["p-new-reuse"][0].conflict_status == "reassignment_conflict"

    # 3. Verify GA4 attribution safety on mutated history
    test_principal = PrincipalContext.full_readonly_for_tests()
    _, ga4_obs = await ga4_query._load_and_attribute(  # type: ignore[attr-defined]
        property_code=ga4_code,
        date_from=d_hist,
        date_to=d_hist,
        principal=test_principal,
    )
    ga4_by_item = {obs.fact.item_id: obs.attribution for obs in ga4_obs}
    # Swapped & post-deletion reused SKUs MUST be ambiguous (never silently reassigned!)
    assert ga4_by_item["SWAP-A"].status == "ambiguous"
    assert ga4_by_item["SWAP-B"].status == "ambiguous"
    assert ga4_by_item["REUSE-1"].status == "ambiguous"
    # Unreused SKU change, cleared->reintroduced, and exact case preserve sole owner
    assert ga4_by_item["CHG-OLD"].status == "matched"
    assert ga4_by_item["CHG-OLD"].external_id == "p-change"
    assert ga4_by_item["CLR-1"].status == "matched"
    assert ga4_by_item["CLR-1"].external_id == "p-clear"
    assert ga4_by_item["CaseSku-1"].status == "matched"
    assert ga4_by_item["CaseSku-1"].external_id == "p-case"

    # 4. Verify Google Ads attribution safety on mutated history
    ads_report = await ads_query.list_products(
        account_code=ads_code,
        date_from=d_hist,
        date_to=d_hist,
        page_size=50,
        principal=test_principal,
    )
    ads_by_item = {row.product_item_id: row for row in ads_report.items}
    assert ads_by_item["swap-a"].match_status == "ambiguous"
    assert ads_by_item["swap-b"].match_status == "ambiguous"
    assert ads_by_item["reuse-1"].match_status == "ambiguous"
    assert ads_by_item["chg-old"].match_status == "matched"
    assert ads_by_item["chg-old"].canonical_title == "Changer Product"
    assert ads_by_item["clr-1"].match_status == "matched"
    assert ads_by_item["casesku-1"].match_status == "matched"

    # 5. Also confirm Unified Intelligence endpoint withholds GA4 & Ads metrics for swapped product
    async with db_manager.session_factory() as session:
        swap_1_sp = await session.scalar(
            select(SourceProductModel)
            .join(SourceSystemModel, SourceProductModel.source_system_id == SourceSystemModel.id)
            .where(
                SourceSystemModel.code == store_code, SourceProductModel.external_id == "p-swap-1"
            )
        )
        assert swap_1_sp is not None

    app = create_app()
    app.state.db_manager = db_manager
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        perf_resp = await client.get(
            f"/api/v1/intelligence/products/{swap_1_sp.canonical_product_id}/performance",
            params={
                "source_code": store_code,
                "date_from": d_hist.isoformat(),
                "date_to": d_hist.isoformat(),
            },
        )
        assert perf_resp.status_code == 200
        perf_body = perf_resp.json()
        assert perf_body["ga4"]["availability"]["state"] in (
            "observations_unmatched",
            "no_observations_in_window",
        )
        assert perf_body["ga4"]["items_viewed"] is None
        assert perf_body["ads"]["availability"]["state"] in (
            "observations_unmatched",
            "no_observations_in_window",
        )
        assert perf_body["ads"]["cost"] is None


@pytest.mark.asyncio
async def test_store_configured_hosts_replace_hardcoded_zoca_assumptions(
    clean_62c_env: tuple[DatabaseManager, str, str],
    tmp_path: Path,
) -> None:
    db_manager, store_a, store_b = clean_62c_env
    ing_service = ProductIngestionService(
        SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    )
    suffix = store_a.rsplit("_", 1)[-1]
    gsc_repo = SqlAlchemyGscIngestionRepository(db_manager.session_factory)

    # Store A configures custom local host; its legit permalink uses its own host
    await ing_service.import_payload(
        {
            "source": {
                "code": store_a,
                "name": "Digalco Clone Store",
                "source_type": "woocommerce",
                "canonical_hosts": [f"shop-{suffix}.example"],
                "local_hosts": [f"digalco-local-{suffix}.ddev.site"],
            },
            "products": [
                _make_woo_item(
                    "d-1",
                    sku="DIG-1",
                    title="Store A Configured Host Widget",
                    permalink=f"https://digalco-local-{suffix}.ddev.site/producto/widget/",
                    price="55.00",
                )
            ],
        },
        fixture_name="store_a.json",
    )

    # Store B configures ONLY storeb-{suffix}.example; zoca.es permalink must be rejected!
    await ing_service.import_payload(
        {
            "source": {
                "code": store_b,
                "name": "Isolated Store B",
                "source_type": "woocommerce",
                "canonical_hosts": [f"storeb-{suffix}.example"],
                "local_hosts": [],
            },
            "products": [
                _make_woo_item(
                    "b-1",
                    sku="STB-1",
                    title="Rogue Zoca URL Product",
                    permalink="https://zoca.es/producto/should-be-rejected-for-store-b/",
                    price="75.00",
                )
            ],
        },
        fixture_name="store_b.json",
    )

    await gsc_repo.upsert_property(
        GscPropertyConfig(
            property_code=f"gsc_62c_{suffix}",
            display_name="Store A GSC",
            site_url=f"https://shop-{suffix}.example/",
            canonical_hosts=(f"shop-{suffix}.example",),
            snapshot_hosts=(f"digalco-local-{suffix}.ddev.site",),
            eligible_source_codes=(store_a,),
            search_type=GSC_SEARCH_TYPE_WEB,
            source_kind="synthetic",
        )
    )

    # Localization sync using custom store prefixes (no Zoca host or Zoca default prefix!)
    tsv = tmp_path / "translations.tsv"
    tsv.write_text(
        "es_post_id\ttrid\tlanguage_code\ttrans_post_id\tpost_name\tpost_status\n"
        "d-1\t700\tfr\t701\twidget-fr\tpublish\n",
        encoding="utf-8",
    )
    loc_svc = LocalizationSyncService(
        SqlAlchemyLocalizationSyncRepository(db_manager.session_factory)
    )
    loc_summary = await loc_svc.sync_from_wpml_tsv(
        source_code=store_a,
        snapshot_id=f"snap_{suffix}",
        snapshot_mode="partial",
        allowed_hosts=(f"shop-{suffix}.example",),
        base_url=f"https://shop-{suffix}.example",
        translations_tsv_path=tsv,
        lang_product_prefixes={"fr": "/fr/boutique/"},
    )
    assert loc_summary.records_created == 1

    async with db_manager.session_factory() as session:
        sp_a = await session.scalar(
            select(SourceProductModel)
            .join(SourceSystemModel, SourceProductModel.source_system_id == SourceSystemModel.id)
            .where(SourceSystemModel.code == store_a, SourceProductModel.external_id == "d-1")
        )
        sp_b = await session.scalar(
            select(SourceProductModel)
            .join(SourceSystemModel, SourceProductModel.source_system_id == SourceSystemModel.id)
            .where(SourceSystemModel.code == store_b, SourceProductModel.external_id == "b-1")
        )
        assert sp_a is not None
        assert sp_b is not None

    app = create_app()
    app.state.db_manager = db_manager
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        detail_a = await client.get(
            f"/api/v1/intelligence/products/{sp_a.canonical_product_id}",
            params={"source_code": store_a},
        )
        assert detail_a.status_code == 200
        urls_a = detail_a.json()["localized_urls"]
        assert {u["normalized_path"] for u in urls_a} == {
            "/producto/widget/",
            "/fr/boutique/widget-fr/",
        }

        detail_b = await client.get(
            f"/api/v1/intelligence/products/{sp_b.canonical_product_id}",
            params={"source_code": store_b},
        )
        assert detail_b.status_code == 200
        # Rogue zoca.es permalink on Store B MUST NOT be exposed as a verified localized URL!
        assert detail_b.json()["localized_urls"] == []


@pytest.mark.asyncio
async def test_digalco_and_zoca_hosts_localized_urls_and_cross_store_rejection(
    clean_62c_env: tuple[DatabaseManager, str, str],
    tmp_path: Path,
) -> None:
    """Verify Digalco and Zoca hosts accept own localized URLs and reject cross-store hosts."""
    db_manager, store_digalco, store_zoca = clean_62c_env
    settings = get_settings()
    digalco_canon, digalco_local = settings.resolve_woo_hosts("digalco_woocommerce")
    zoca_canon, zoca_local = settings.resolve_woo_hosts("zoca_woocommerce")

    ing_service = ProductIngestionService(
        SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    )
    suffix = store_digalco.rsplit("_", 1)[-1]

    await ing_service.import_payload(
        {
            "source": {
                "code": store_digalco,
                "name": "Digalco Store Clone",
                "source_type": "woocommerce_rest",
                "canonical_hosts": list(digalco_canon),
                "local_hosts": list(digalco_local),
            },
            "products": [
                _make_woo_item(
                    "dig-ok",
                    sku="DIG-OK-1",
                    title="Digalco Local URL Item",
                    permalink="https://digalco-local.ddev.site/tienda/disco-duro-es/",
                    price="39.00",
                ),
                _make_woo_item(
                    "dig-rogue-zoca",
                    sku="DIG-ROGUE-1",
                    title="Digalco Cross-Store Rogue URL",
                    permalink="https://zoca.es/producto/should-be-rejected-in-digalco/",
                    price="49.00",
                ),
            ],
        },
        fixture_name="digalco_hosts.json",
    )

    await ing_service.import_payload(
        {
            "source": {
                "code": store_zoca,
                "name": "Zoca Store Clone",
                "source_type": "woocommerce_rest",
                "canonical_hosts": list(zoca_canon),
                "local_hosts": list(zoca_local),
            },
            "products": [
                _make_woo_item(
                    "zoc-ok",
                    sku="ZOC-OK-1",
                    title="Zoca Canonical URL Item",
                    permalink="https://www.zoca.es/producto/ssd-zoca-es/",
                    price="89.00",
                ),
                _make_woo_item(
                    "zoc-rogue-digalco",
                    sku="ZOC-ROGUE-1",
                    title="Zoca Cross-Store Rogue URL",
                    permalink="https://digalco.com/tienda/should-be-rejected-in-zoca/",
                    price="99.00",
                ),
            ],
        },
        fixture_name="zoca_hosts.json",
    )

    # Sync localized URLs on Digalco domain (digalco.com) with /tienda/ and /pt-pt/produto/
    dig_tsv = tmp_path / "dig_translations.tsv"
    dig_tsv.write_text(
        "es_post_id\ttrid\tlanguage_code\ttrans_post_id\tpost_name\tpost_status\n"
        "dig-ok\t910\ten\t911\thard-drive-en\tpublish\n"
        "dig-ok\t910\tpt-pt\t912\tdisco-rigido-pt\tpublish\n",
        encoding="utf-8",
    )
    loc_svc = LocalizationSyncService(
        SqlAlchemyLocalizationSyncRepository(db_manager.session_factory)
    )
    dig_loc = await loc_svc.sync_from_wpml_tsv(
        source_code=store_digalco,
        snapshot_id=f"snap_dig_{suffix}",
        snapshot_mode="partial",
        allowed_hosts=digalco_canon,
        base_url=f"https://{digalco_canon[0]}",
        translations_tsv_path=dig_tsv,
        lang_product_prefixes={
            "es": "/tienda/",
            "en": "/en/tienda/",
            "pt-pt": "/pt-pt/produto/",
        },
    )
    assert dig_loc.records_created == 2

    # Sync localized URLs on Zoca canonical domain (zoca.es)
    zoc_tsv = tmp_path / "zoc_translations.tsv"
    zoc_tsv.write_text(
        "es_post_id\ttrid\tlanguage_code\ttrans_post_id\tpost_name\tpost_status\n"
        "zoc-ok\t920\tfr\t921\tssd-zoca-fr\tpublish\n",
        encoding="utf-8",
    )
    zoc_loc = await loc_svc.sync_from_wpml_tsv(
        source_code=store_zoca,
        snapshot_id=f"snap_zoc_{suffix}",
        snapshot_mode="partial",
        allowed_hosts=zoca_canon,
        base_url=f"https://{zoca_canon[0]}",
        translations_tsv_path=zoc_tsv,
    )
    assert zoc_loc.records_created == 1

    # Localization snapshot MUST reject cross-store base URL (Zoca URL pushed into Digalco snapshot)
    rogue_loc = await loc_svc.sync_from_wpml_tsv(
        source_code=store_digalco,
        snapshot_id=f"snap_rogue_{suffix}",
        snapshot_mode="partial",
        allowed_hosts=digalco_canon,
        base_url="https://zoca.es",
        translations_tsv_path=dig_tsv,
        lang_product_prefixes={"es": "/tienda/", "en": "/en/tienda/", "pt-pt": "/pt-pt/produto/"},
    )
    assert rogue_loc.records_created == 0
    assert rogue_loc.records_skipped == 2

    async with db_manager.session_factory() as session:
        rows = (
            await session.execute(
                select(SourceProductModel.external_id, SourceProductModel.canonical_product_id)
                .join(
                    SourceSystemModel, SourceProductModel.source_system_id == SourceSystemModel.id
                )
                .where(SourceSystemModel.code.in_([store_digalco, store_zoca]))
            )
        ).all()
        canon_by_ext = {ext_id: cid for ext_id, cid in rows}

    app = create_app()
    app.state.db_manager = db_manager
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_dig_ok = await client.get(
            f"/api/v1/intelligence/products/{canon_by_ext['dig-ok']}",
            params={"source_code": store_digalco},
        )
        assert r_dig_ok.status_code == 200
        assert {u["normalized_path"] for u in r_dig_ok.json()["localized_urls"]} == {
            "/tienda/disco-duro-es/",
            "/en/tienda/hard-drive-en/",
            "/pt-pt/produto/disco-rigido-pt/",
        }

        r_dig_rogue = await client.get(
            f"/api/v1/intelligence/products/{canon_by_ext['dig-rogue-zoca']}",
            params={"source_code": store_digalco},
        )
        assert r_dig_rogue.status_code == 200
        assert r_dig_rogue.json()["localized_urls"] == []

        r_zoc_ok = await client.get(
            f"/api/v1/intelligence/products/{canon_by_ext['zoc-ok']}",
            params={"source_code": store_zoca},
        )
        assert r_zoc_ok.status_code == 200
        assert {u["normalized_path"] for u in r_zoc_ok.json()["localized_urls"]} == {
            "/producto/ssd-zoca-es/",
            "/fr/produit/ssd-zoca-fr/",
        }

        r_zoc_rogue = await client.get(
            f"/api/v1/intelligence/products/{canon_by_ext['zoc-rogue-digalco']}",
            params={"source_code": store_zoca},
        )
        assert r_zoc_rogue.status_code == 200
        assert r_zoc_rogue.json()["localized_urls"] == []
