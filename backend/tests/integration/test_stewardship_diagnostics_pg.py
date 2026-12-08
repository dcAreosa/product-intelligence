from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import text

from product_intelligence.application.analytics_queries import AnalyticsQueryService
from product_intelligence.application.reconciliation_service import ObservabilityQueryService
from product_intelligence.application.stewardship_service import StewardshipQueryService
from product_intelligence.domain.analytics import (
    ACTIVE_GA4_REPORT_DEFINITION,
    Ga4ItemClassificationConfig,
    Ga4ItemClassificationRule,
)
from product_intelligence.domain.auth import AnalyticalAuthorizationError, PrincipalContext
from product_intelligence.domain.reconciliation import ReconciliationDecisionFilterQuery
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.ads_repository import SqlAlchemyAdsQueryRepository
from product_intelligence.infrastructure.db.analytics_repository import (
    SqlAlchemyAnalyticsQueryRepository,
)
from product_intelligence.infrastructure.db.gsc_repository import SqlAlchemyGscQueryRepository
from product_intelligence.infrastructure.db.models import (
    AdsAccountModel,
    AdsProductDailyFactModel,
    AnalyticsPropertyModel,
    CanonicalProductModel,
    Ga4ItemDailyFactModel,
    GscPageDailyFactModel,
    GscPropertyModel,
    MatchCandidateModel,
    ReconciliationDecisionModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.reconciliation_repository import (
    SqlAlchemyObservabilityQueryRepository,
)
from product_intelligence.infrastructure.db.session import DatabaseManager
from product_intelligence.infrastructure.db.stewardship_repository import (
    SqlAlchemyStewardshipQueryRepository,
)


async def _truncate_all(db_manager: DatabaseManager) -> None:
    async with db_manager.session_factory() as session, session.begin():
        await session.execute(
            text(
                """
                TRUNCATE TABLE
                    reconciliation_decisions,
                    match_candidates,
                    source_product_url_aliases,
                    gsc_page_daily_facts,
                    gsc_properties,
                    ga4_item_daily_facts,
                    analytics_properties,
                    ads_product_daily_facts,
                    ads_accounts,
                    source_products,
                    canonical_products,
                    source_systems
                RESTART IDENTITY CASCADE
                """
            )
        )


@pytest.mark.asyncio
async def test_stewardship_2i1_full_diagnostics_and_authorization() -> None:
    settings = get_settings()
    db_manager = DatabaseManager(settings.database_url)
    try:
        await _truncate_all(db_manager)
        now = datetime.now(UTC)

        async with db_manager.session_factory() as session, session.begin():
            store_a = SourceSystemModel(
                code="store_a",
                name="Store A",
                source_type="woocommerce",
                canonical_hosts=["store-a.test"],
                local_hosts=[],
            )
            store_b = SourceSystemModel(
                code="store_b",
                name="Store B",
                source_type="woocommerce",
                canonical_hosts=["store-b.test"],
                local_hosts=[],
            )
            store_clean = SourceSystemModel(
                code="store_clean",
                name="Clean Store",
                source_type="woocommerce",
                canonical_hosts=["clean.test"],
                local_hosts=[],
            )
            session.add_all([store_a, store_b, store_clean])
            await session.flush()

            # Canonical products
            cp_a1 = CanonicalProductModel(canonical_slug="a-dup-1", title="Dup Laptop ES")
            cp_a2 = CanonicalProductModel(canonical_slug="a-dup-2", title="Dup Laptop FR Orphan")
            cp_a3 = CanonicalProductModel(canonical_slug="a-uniq-1", title="Unique Laptop")
            cp_b1 = CanonicalProductModel(canonical_slug="b-uniq-1", title="Store B Laptop")
            cp_c1 = CanonicalProductModel(canonical_slug="c-clean-1", title="Clean Product")
            session.add_all([cp_a1, cp_a2, cp_a3, cp_b1, cp_c1])
            await session.flush()

            # Store A: 2 rows with duplicate SKU + duplicate dcatalogo_id (localization split)
            # + 1 unique row
            sp_a1 = SourceProductModel(
                source_system_id=store_a.id,
                canonical_product_id=cp_a1.id,
                external_id="1001",
                sku="DUP-SKU-1",
                dcatalogo_id="7701",
                language_code="es",
                title="Dup Laptop ES",
                status="publish",
                product_type="simple",
                price_amount=Decimal("299.00"),
                currency="EUR",
                stock_status="instock",
                stock_quantity=4,
                permalink="https://store-a.test/producto/dup-laptop-es/",
                content_hash="h-a1",
                raw_payload={"translations": {"es": "1001", "fr": "1002", "pt-pt": "1003"}},
            )
            sp_a2 = SourceProductModel(
                source_system_id=store_a.id,
                canonical_product_id=cp_a2.id,
                external_id="1002",
                sku="DUP-SKU-1",
                dcatalogo_id="7701",
                language_code="es",
                title="Dup Laptop FR Orphan",
                status="publish",
                product_type="simple",
                price_amount=Decimal("299.00"),
                currency="EUR",
                stock_status="outofstock",
                stock_quantity=0,
                permalink="https://store-a.test/producto/dup-laptop-fr/",
                content_hash="h-a2",
                raw_payload={"translations": {"es": "1002"}},
            )
            sp_a3 = SourceProductModel(
                source_system_id=store_a.id,
                canonical_product_id=cp_a3.id,
                external_id="1003",
                sku="UNIQ-SKU-1",
                dcatalogo_id="7702",
                language_code="es",
                title="Unique Laptop",
                status="publish",
                product_type="simple",
                price_amount=Decimal("499.00"),
                currency="EUR",
                stock_status="instock",
                stock_quantity=10,
                permalink="https://store-a.test/producto/unique-laptop/",
                content_hash="h-a3",
                raw_payload={"translations": {"es": "1003"}},
            )
            sp_b1 = SourceProductModel(
                source_system_id=store_b.id,
                canonical_product_id=cp_b1.id,
                external_id="2001",
                sku="UNIQ-SKU-1",
                dcatalogo_id="8801",
                language_code="es",
                title="Store B Laptop",
                status="publish",
                product_type="simple",
                price_amount=Decimal("499.00"),
                currency="EUR",
                stock_status="instock",
                stock_quantity=3,
                permalink="https://store-b.test/producto/b-laptop/",
                content_hash="h-b1",
                raw_payload={},
            )
            sp_c1 = SourceProductModel(
                source_system_id=store_clean.id,
                canonical_product_id=cp_c1.id,
                external_id="3001",
                sku="CLEAN-1",
                dcatalogo_id="9901",
                language_code="es",
                title="Clean Product",
                status="publish",
                product_type="simple",
                price_amount=Decimal("100.00"),
                currency="EUR",
                stock_status="instock",
                stock_quantity=5,
                permalink="https://clean.test/producto/clean-1/",
                content_hash="h-c1",
                raw_payload={},
            )
            session.add_all([sp_a1, sp_a2, sp_a3, sp_b1, sp_c1])
            await session.flush()

            # Active localized alias on primary sp_a1
            session.add(
                SourceProductUrlAliasModel(
                    source_system_id=store_a.id,
                    source_product_id=sp_a1.id,
                    normalized_path="/fr/produit/dup-laptop-fr/",
                    reference_url="https://store-a.test/fr/produit/dup-laptop-fr/",
                    language_code="fr",
                    alias_type="wpml_translation",
                    provenance="test_snapshot",
                    is_active=True,
                )
            )

            # Cross-store candidate & decision touching BOTH store_a and store_b
            cand_ab = MatchCandidateModel(
                left_source_product_id=sp_a3.id,
                right_source_product_id=sp_b1.id,
                rule_name="exact_sku_and_normalized_title",
                confidence_score=Decimal("0.880"),
                evidence={"sku": "UNIQ-SKU-1"},
                status="rejected",
            )
            session.add(cand_ab)
            await session.flush()

            dec_cross = ReconciliationDecisionModel(
                candidate_id=cand_ab.id,
                source_product_id=sp_a3.id,
                target_canonical_product_id=cp_a3.id,
                previous_canonical_product_id=cp_b1.id,
                decision="rejected",
                reason="Cross-store test rejection",
                decided_by="test_admin",
                decided_at=now,
            )
            # Single-store decision touching ONLY store_a
            dec_single_a = ReconciliationDecisionModel(
                candidate_id=None,
                source_product_id=sp_a1.id,
                target_canonical_product_id=cp_a1.id,
                previous_canonical_product_id=cp_a1.id,
                decision="reassigned",
                reason="Single-store split audit",
                decided_by="test_admin",
                decided_at=now,
            )
            # Historical decision with unresolved affected-source relationships (all FKs null)
            dec_unresolved = ReconciliationDecisionModel(
                candidate_id=None,
                source_product_id=None,
                target_canonical_product_id=None,
                previous_canonical_product_id=None,
                decision="rejected",
                reason="Historical decision after referenced records removed",
                decided_by="test_admin",
                decided_at=now,
            )
            session.add_all([dec_cross, dec_single_a, dec_unresolved])

            # GA4 property + facts (matched, ambiguous, supplementary AMP00140, unmatched)
            ga4_prop = AnalyticsPropertyModel(
                property_code="store-a-ga4",
                display_name="Store A GA4",
                time_zone="Europe/Madrid",
                currency_code="EUR",
                eligible_source_codes=["store_a"],
                item_id_strategy="sku",
                source_kind="synthetic",
                lifecycle_status="active",
                is_preferred=True,
            )
            session.add(ga4_prop)
            await session.flush()

            d = date(2026, 11, 1)
            session.add_all(
                [
                    Ga4ItemDailyFactModel(
                        property_id=ga4_prop.id,
                        report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                        report_date=d,
                        item_id="UNIQ-SKU-1",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=100,
                        items_added_to_cart=10,
                        items_purchased=4,
                        item_revenue=Decimal("1000.00"),
                        content_hash="g1",
                    ),
                    Ga4ItemDailyFactModel(
                        property_id=ga4_prop.id,
                        report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                        report_date=d,
                        item_id="DUP-SKU-1",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=25,
                        items_added_to_cart=2,
                        items_purchased=1,
                        item_revenue=Decimal("300.00"),
                        content_hash="g2",
                    ),
                    Ga4ItemDailyFactModel(
                        property_id=ga4_prop.id,
                        report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                        report_date=d,
                        item_id="AMP00140",
                        item_variant="UNIQ-SKU-1",
                        normalized_item_variant="UNIQ-SKU-1",
                        currency_code="EUR",
                        items_viewed=0,
                        items_added_to_cart=5,
                        items_purchased=2,
                        item_revenue=Decimal("120.50"),
                        content_hash="g3",
                    ),
                    Ga4ItemDailyFactModel(
                        property_id=ga4_prop.id,
                        report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                        report_date=d,
                        item_id="BUNDLE-MISSING",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=12,
                        items_added_to_cart=1,
                        items_purchased=0,
                        item_revenue=Decimal("0.00"),
                        content_hash="g4",
                    ),
                ]
            )

            # Ads account + facts (matched, ambiguous 2 offers, unmatched, blank)
            ads_acct = AdsAccountModel(
                account_code="store-a-ads",
                customer_id="1234567890",
                display_name="Store A Ads",
                time_zone="Europe/Madrid",
                currency_code="EUR",
                eligible_source_codes=["store_a"],
                source_kind="synthetic",
            )
            session.add(ads_acct)
            await session.flush()

            session.add_all(
                [
                    AdsProductDailyFactModel(
                        account_id=ads_acct.id,
                        report_definition="daily_shopping_performance_v1",
                        report_date=d,
                        campaign_id="c1",
                        campaign_name="Shopping",
                        advertising_channel_type="SHOPPING",
                        merchant_id="m1",
                        product_item_id="dup-sku-1",
                        raw_product_item_id="dup-sku-1",
                        normalized_sku="DUP-SKU-1",
                        product_language="es",
                        raw_product_language="es",
                        product_feed_label="ES",
                        raw_feed_label="ES",
                        currency_code="EUR",
                        impressions=100,
                        clicks=5,
                        cost_micros=4_500_000,
                        conversions=Decimal("0"),
                        conversions_value=Decimal("0"),
                        content_hash="a1",
                    ),
                    AdsProductDailyFactModel(
                        account_id=ads_acct.id,
                        report_definition="daily_shopping_performance_v1",
                        report_date=d,
                        campaign_id="c1",
                        campaign_name="Shopping",
                        advertising_channel_type="SHOPPING",
                        merchant_id="m1",
                        product_item_id="dup-sku-1",
                        raw_product_item_id="dup-sku-1",
                        normalized_sku="DUP-SKU-1",
                        product_language="fr",
                        raw_product_language="fr",
                        product_feed_label="FR",
                        raw_feed_label="FR",
                        currency_code="EUR",
                        impressions=50,
                        clicks=2,
                        cost_micros=1_500_000,
                        conversions=Decimal("0"),
                        conversions_value=Decimal("0"),
                        content_hash="a2",
                    ),
                    AdsProductDailyFactModel(
                        account_id=ads_acct.id,
                        report_definition="daily_shopping_performance_v1",
                        report_date=d,
                        campaign_id="c1",
                        campaign_name="Shopping",
                        advertising_channel_type="SHOPPING",
                        merchant_id="m1",
                        product_item_id="bundle-missing",
                        raw_product_item_id="bundle-missing",
                        normalized_sku="BUNDLE-MISSING",
                        product_language="es",
                        raw_product_language="es",
                        product_feed_label="ES",
                        raw_feed_label="ES",
                        currency_code="EUR",
                        impressions=40,
                        clicks=3,
                        cost_micros=1_250_000,
                        conversions=Decimal("0"),
                        conversions_value=Decimal("0"),
                        content_hash="a3",
                    ),
                    AdsProductDailyFactModel(
                        account_id=ads_acct.id,
                        report_definition="daily_shopping_performance_v1",
                        report_date=d,
                        campaign_id="c1",
                        campaign_name="Shopping",
                        advertising_channel_type="SHOPPING",
                        merchant_id="m1",
                        product_item_id="",
                        raw_product_item_id="",
                        normalized_sku=None,
                        product_language="es",
                        raw_product_language="es",
                        product_feed_label="ES",
                        raw_feed_label="ES",
                        currency_code="EUR",
                        impressions=20,
                        clicks=1,
                        cost_micros=800_000,
                        conversions=Decimal("0"),
                        conversions_value=Decimal("0"),
                        content_hash="a4",
                    ),
                ]
            )

            # GSC property + facts (1 matched direct, 1 unresolved product-like fallback URL)
            gsc_prop = GscPropertyModel(
                property_code="store-a-gsc",
                display_name="Store A GSC",
                site_url="https://store-a.test/",
                canonical_hosts=["store-a.test"],
                snapshot_hosts=[],
                eligible_source_codes=["store_a"],
                search_type="web",
                source_kind="synthetic",
            )
            session.add(gsc_prop)
            await session.flush()

            session.add_all(
                [
                    GscPageDailyFactModel(
                        gsc_property_id=gsc_prop.id,
                        report_definition="daily_page_web_final_v1",
                        report_date=d,
                        search_type="web",
                        raw_page_url="https://store-a.test/producto/unique-laptop/",
                        normalized_path="/producto/unique-laptop/",
                        clicks=20,
                        impressions=200,
                        reported_position=Decimal("3.0"),
                        position_impressions_sum=Decimal("600.0"),
                        content_hash="s1",
                    ),
                    GscPageDailyFactModel(
                        gsc_property_id=gsc_prop.id,
                        report_definition="daily_page_web_final_v1",
                        report_date=d,
                        search_type="web",
                        raw_page_url="https://store-a.test/it/producto/unique-laptop/",
                        normalized_path="/it/producto/unique-laptop/",
                        clicks=2,
                        impressions=35,
                        reported_position=Decimal("8.0"),
                        position_impressions_sum=Decimal("280.0"),
                        content_hash="s2",
                    ),
                ]
            )

        cls_cfg = Ga4ItemClassificationConfig.from_rules(
            [
                Ga4ItemClassificationRule(
                    property_code="store-a-ga4",
                    rule_name="store_a_amp",
                    classification="supplementary_addon",
                    item_id_pattern="^AMP[0-9]+$",
                    label="Supplementary add-on option",
                    provenance="Test verified add-on rule",
                    parent_sku_source="item_variant",
                )
            ]
        )

        stew_repo = SqlAlchemyStewardshipQueryRepository(db_manager.session_factory)
        ga4_repo = SqlAlchemyAnalyticsQueryRepository(db_manager.session_factory)
        ads_repo = SqlAlchemyAdsQueryRepository(db_manager.session_factory)
        gsc_repo = SqlAlchemyGscQueryRepository(db_manager.session_factory)
        obs_repo = SqlAlchemyObservabilityQueryRepository(db_manager.session_factory)

        admin = PrincipalContext.default_local_dev()
        store_a_only = PrincipalContext(
            principal_id="analyst-a",
            role="scoped_analyst",
            allowed_source_codes=frozenset({"store_a"}),
            allowed_gsc_properties=frozenset({"store-a-gsc"}),
            allowed_ga4_properties=frozenset({"store-a-ga4"}),
            allowed_ads_accounts=frozenset({"store-a-ads"}),
            allow_all_scopes=False,
            read_only=True,
            auth_mode="bearer_token",
        )

        stew_svc = StewardshipQueryService(
            stewardship_repo=stew_repo,
            analytics_repo=ga4_repo,
            ads_repo=ads_repo,
            gsc_repo=gsc_repo,
            classification_config=cls_cfg,
            default_principal=admin,
        )

        # 1. Intra-store diagnostics (STW-01): duplicate SKU + dcatalogo_id vs unique external_id
        intra = await stew_svc.get_intra_store_diagnostics(
            source_code="store_a",
            identifier_kind="all",
            date_from=date(2026, 10, 1),
            date_to=date(2026, 11, 30),
            principal=admin,
        )
        assert intra.external_id_unique_enforced is True
        assert intra.duplicate_external_id_groups == 0
        assert intra.duplicate_sku_group_count == 1
        assert intra.duplicate_sku_product_count == 2
        assert intra.duplicate_dcatalogo_id_group_count == 1
        assert intra.duplicate_dcatalogo_id_product_count == 2
        assert intra.suspected_localization_anomaly_groups == 1
        assert intra.total_ga4_withheld_revenue == Decimal("300.00")
        assert intra.total_ads_withheld_cost == Decimal("6.00")
        sku_grp = next(g for g in intra.groups if g.identifier_kind == "sku")
        assert sku_grp.co_occurring_identifier_kinds == ("dcatalogo_id",)
        assert sku_grp.structural_pattern == "suspected_localization_anomaly"
        assert sku_grp.attribution_impact.ads_distinct_offers == 2

        # Clean store empty state
        clean_intra = await stew_svc.get_intra_store_diagnostics(
            source_code="store_clean",
            principal=admin,
        )
        assert clean_intra.duplicate_sku_group_count == 0
        assert clean_intra.duplicate_dcatalogo_id_group_count == 0
        assert clean_intra.groups == ()

        # Unauthorized store blocked
        with pytest.raises(AnalyticalAuthorizationError):
            await stew_svc.get_intra_store_diagnostics(
                source_code="store_b",
                principal=store_a_only,
            )

        # 2. Attribution quality (STW-02, STW-03, STW-08)
        attr_q = await stew_svc.get_attribution_quality_diagnostics(
            source_code="store_a",
            date_from=date(2026, 10, 1),
            date_to=date(2026, 11, 30),
            principal=store_a_only,
        )
        # GSC fallback disabled & unresolved URL surfaced
        assert attr_q.gsc.fallback_matching_enabled is False
        assert attr_q.gsc.matched_url_count == 1
        assert attr_q.gsc.unresolved_product_url_count == 1
        assert attr_q.gsc.unresolved_clicks == 2
        assert attr_q.gsc.unresolved_impressions == 35

        # GA4 buckets separated cleanly
        assert attr_q.ga4.ambiguous_distinct_item_ids == 1
        assert attr_q.ga4.ambiguous_totals.item_revenue == Decimal("300.00")
        assert attr_q.ga4.supplementary_distinct_item_ids == 1
        assert attr_q.ga4.supplementary_totals.item_revenue == Decimal("120.50")
        assert attr_q.ga4.supplementary_totals.items_added_to_cart == 5
        assert attr_q.ga4.supplementary_totals.items_purchased == 2
        assert attr_q.ga4.supplementary_items[0].parent_resolution_status == "resolved"
        assert attr_q.ga4.supplementary_items[0].observed_parent_skus == ("UNIQ-SKU-1",)
        assert attr_q.ga4.unmatched_unclassified_distinct_item_ids == 1
        assert attr_q.ga4.unmatched_items[0].item_id == "BUNDLE-MISSING"

        # Ads buckets & distinct offers
        assert attr_q.ads.ambiguous_distinct_identifiers == 1
        assert attr_q.ads.ambiguous_distinct_offers == 2
        assert attr_q.ads.ambiguous_totals.cost == Decimal("6.00")
        assert attr_q.ads.unmatched_distinct_identifiers == 1
        assert attr_q.ads.unmatched_totals.cost == Decimal("1.25")
        assert attr_q.ads.blank_item_id_summary is not None
        assert attr_q.ads.blank_item_id_summary.cost == Decimal("0.80")

        # Cross-channel exact corroborations (DUP-SKU-1 and BUNDLE-MISSING)
        corr_ids = {c.normalized_identifier for c in attr_q.cross_channel_corroborations}
        assert corr_ids == {"DUP-SKU-1", "BUNDLE-MISSING"}

        # 3. Verify GA4 AnalyticsQueryService totals & coverage are IDENTICAL with vs without rules
        ga4_svc_with_rules = AnalyticsQueryService(
            repository=ga4_repo,
            classification_config=cls_cfg,
            default_principal=admin,
        )
        ga4_svc_no_rules = AnalyticsQueryService(
            repository=ga4_repo,
            classification_config=Ga4ItemClassificationConfig.empty(),
            default_principal=admin,
        )
        sum_with = await ga4_svc_with_rules.get_summary(
            property_code="store-a-ga4",
            date_from=date(2026, 10, 1),
            date_to=date(2026, 11, 30),
        )
        sum_without = await ga4_svc_no_rules.get_summary(
            property_code="store-a-ga4",
            date_from=date(2026, 10, 1),
            date_to=date(2026, 11, 30),
        )
        assert sum_with.reported_totals == sum_without.reported_totals
        assert sum_with.attributed_totals == sum_without.attributed_totals
        assert sum_with.unattributed_totals == sum_without.unattributed_totals
        assert sum_with.unmatched_fact_rows == sum_without.unmatched_fact_rows
        assert sum_with.attributed_revenue_coverage == sum_without.attributed_revenue_coverage
        assert sum_with.supplementary_classification is not None
        assert sum_with.supplementary_classification.distinct_item_ids == 1
        assert sum_with.supplementary_classification.totals.item_revenue == Decimal("120.50")
        assert sum_with.supplementary_classification.unclassified_unmatched_distinct_item_ids == 1
        assert sum_without.supplementary_classification is not None
        assert sum_without.supplementary_classification.configured_rules_count == 0
        assert sum_without.supplementary_classification.distinct_item_ids == 0

        # 4. Reconciliation decision history (STW-07) pagination & cross-source auth
        obs_svc = ObservabilityQueryService(repository=obs_repo, default_principal=admin)
        admin_page = await obs_svc.list_decisions_page(
            ReconciliationDecisionFilterQuery(limit=1, offset=0),
            principal=admin,
        )
        assert admin_page.total == 3
        assert len(admin_page.items) == 1

        # Principal scoped ONLY to store_a MUST NOT see cross-store OR unresolved-source decisions,
        # and BOTH returned rows and pagination total must exclude them (fail closed).
        scoped_page = await obs_svc.list_decisions_page(
            ReconciliationDecisionFilterQuery(limit=50, offset=0),
            principal=store_a_only,
        )
        assert scoped_page.total == 1
        assert len(scoped_page.items) == 1
        assert scoped_page.items[0].decision == "reassigned"
        assert scoped_page.items[0].affected_source_codes == ("store_a",)
    finally:
        await db_manager.dispose()
