"""PostgreSQL integration tests for repeatable WPML localization snapshot synchronization."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from product_intelligence.application.gsc_queries import GscQueryService
from product_intelligence.application.gsc_sync import GscReportSyncService
from product_intelligence.application.localization_sync import LocalizationSyncService
from product_intelligence.domain.gsc import (
    GscConflictError,
    GscPropertyConfig,
    GscReportRowInput,
    GscSearchAnalyticsClient,
    GscSearchAnalyticsPage,
    GscValidationError,
    SourceProductUrlAliasInput,
)
from product_intelligence.domain.localization import (
    LocalizationSnapshot,
    PrimaryProductPermalinkEntry,
    VerifiedTranslationEntry,
)
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.gsc_repository import (
    SqlAlchemyGscIngestionRepository,
    SqlAlchemyGscQueryRepository,
)
from product_intelligence.infrastructure.db.localization_repository import (
    SqlAlchemyLocalizationSyncRepository,
)
from product_intelligence.infrastructure.db.models import (
    CanonicalProductModel,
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
from product_intelligence.infrastructure.db.session import DatabaseManager


class _StaticGscClient(GscSearchAnalyticsClient):
    def __init__(self, rows: tuple[GscReportRowInput, ...]) -> None:
        self._rows = rows

    async def query_search_analytics_page(
        self,
        *,
        site_url: str,
        date_start: date,
        date_end: date,
        dimensions: object,
        search_type: object,
        data_state: object,
        aggregation_type: str,
        row_limit: int,
        start_row: int,
    ) -> GscSearchAnalyticsPage:
        return GscSearchAnalyticsPage(
            rows=self._rows if start_row == 0 else (),
            response_aggregation_type="byPage",
        )


async def _seed_two_products(db: DatabaseManager) -> tuple[int, int]:
    async with db.session_factory() as session, session.begin():
        for model in (
            GscPageDailyFactModel,
            GscImportRunModel,
            GscPropertyModel,
            MatchCandidateModel,
            ReconciliationDecisionModel,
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

        src = SourceSystemModel(
            code="zoca_woocommerce",
            name="Zoca WooCommerce",
            source_type="woocommerce_rest",
        )
        session.add(src)
        await session.flush()

        c1 = CanonicalProductModel(canonical_slug="p1", title="Product 1")
        c2 = CanonicalProductModel(canonical_slug="p2", title="Product 2")
        session.add_all([c1, c2])
        await session.flush()

        sp1 = SourceProductModel(
            source_system_id=src.id,
            canonical_product_id=c1.id,
            external_id="1001",
            sku="SKU1",
            language_code="es",
            title="Product 1",
            status="publish",
            product_type="simple",
            currency="EUR",
            stock_status="instock",
            permalink="https://zoca-local.ddev.site/producto/p1-es-1/",
            is_active=True,
            content_hash="h1",
            raw_payload={},
        )
        sp2 = SourceProductModel(
            source_system_id=src.id,
            canonical_product_id=c2.id,
            external_id="1002",
            sku="SKU2",
            language_code="es",
            title="Product 2",
            status="publish",
            product_type="simple",
            currency="EUR",
            stock_status="instock",
            permalink="https://zoca-local.ddev.site/producto/p2-es-2/",
            is_active=True,
            content_hash="h2",
            raw_payload={},
        )
        session.add_all([sp1, sp2])
        await session.flush()
        return c1.id, c2.id


@pytest.mark.asyncio
async def test_localization_snapshot_lifecycle_fallbacks_and_rollback() -> None:
    db = DatabaseManager(get_settings().database_url)
    try:
        c1_id, _ = await _seed_two_products(db)
        loc_repo = SqlAlchemyLocalizationSyncRepository(db.session_factory)
        loc_svc = LocalizationSyncService(loc_repo)
        gsc_repo = SqlAlchemyGscIngestionRepository(db.session_factory)

        # Preserve a historical_redirect alias across complete snapshots
        await gsc_repo.sync_url_aliases(
            source_code="zoca_woocommerce",
            aliases=[
                SourceProductUrlAliasInput(
                    source_code="zoca_woocommerce",
                    source_product_external_id="1001",
                    normalized_path="/producto/old-p1-es-1/",
                    reference_url="https://zoca.es/producto/old-p1-es-1/",
                    language_code="es",
                    alias_type="historical_redirect",
                    provenance="manual_301",
                )
            ],
        )

        # 1. Incomplete primary_products rejected in complete mode without deactivating anything
        incomplete_snap = LocalizationSnapshot(
            schema_version=1,
            source_code="zoca_woocommerce",
            snapshot_id="snap-incomplete",
            snapshot_mode="complete",
            allowed_hosts=("zoca.es", "zoca-local.ddev.site"),
            primary_products=(
                PrimaryProductPermalinkEntry(
                    external_id="1001",
                    wpml_trid="10",
                    permalink="https://zoca.es/producto/p1-es-1/",
                    post_status="publish",
                ),
            ),
            translations=(),
        )
        with pytest.raises(GscValidationError, match="Refusing complete localization sync"):
            await loc_svc.sync_snapshot(incomplete_snap)

        # 2. Complete coherent snapshot with genuine fr translation + en display fallback
        snap1 = LocalizationSnapshot(
            schema_version=1,
            source_code="zoca_woocommerce",
            snapshot_id="snap-1",
            snapshot_mode="complete",
            allowed_hosts=("zoca.es", "zoca-local.ddev.site"),
            primary_products=(
                PrimaryProductPermalinkEntry(
                    external_id="1001",
                    wpml_trid="10",
                    permalink="https://zoca.es/producto/p1-es-1/",
                    post_status="publish",
                ),
                PrimaryProductPermalinkEntry(
                    external_id="1002",
                    wpml_trid="20",
                    permalink="https://zoca.es/producto/p2-es-2/",
                    post_status="publish",
                ),
            ),
            translations=(
                VerifiedTranslationEntry(
                    primary_external_id="1001",
                    wpml_trid="10",
                    language_code="fr",
                    localized_post_id="2001",
                    localized_permalink="https://zoca.es/fr/produit/p1-fr-1/",
                    localized_post_status="publish",
                    alias_type="wpml_translation",
                    verification_method="wpml_trid_db_snapshot",
                    provenance="wpml_trid:10:post:2001",
                ),
                VerifiedTranslationEntry(
                    primary_external_id="1001",
                    wpml_trid="10",
                    language_code="en",
                    localized_post_id="1001",
                    localized_permalink="https://zoca.es/en/producto/p1-es-1/",
                    localized_post_status="publish",
                    alias_type="wpml_display_fallback",
                    verification_method="wpml_display_as_translated_db",
                    provenance="wpml_trid:10:fallback_from:1001",
                ),
                # Cross-host URL must be skipped, not accepted
                VerifiedTranslationEntry(
                    primary_external_id="1002",
                    wpml_trid="20",
                    language_code="fr",
                    localized_post_id="2002",
                    localized_permalink="https://foreign.example/fr/produit/p2-fr-2/",
                    localized_post_status="publish",
                    alias_type="wpml_translation",
                    verification_method="wpml_trid_db_snapshot",
                    provenance="wpml_trid:20:post:2002",
                ),
            ),
        )
        res1 = await loc_svc.sync_snapshot(snap1)
        assert res1.primary_validated == 2
        assert res1.records_created == 2
        assert res1.records_skipped == 1
        assert res1.records_deactivated == 0

        # 3. Idempotent refresh -> 2 unchanged
        res2 = await loc_svc.sync_snapshot(snap1)
        assert res2.records_unchanged == 2
        assert res2.records_created == 0
        assert res2.records_updated == 0

        # 4. Partial snapshot does NOT deactivate existing aliases
        partial_snap = LocalizationSnapshot(
            schema_version=1,
            source_code="zoca_woocommerce",
            snapshot_id="snap-partial",
            snapshot_mode="partial",
            allowed_hosts=("zoca.es",),
            primary_products=(),
            translations=(
                VerifiedTranslationEntry(
                    primary_external_id="1002",
                    wpml_trid="20",
                    language_code="pt-pt",
                    localized_post_id="3002",
                    localized_permalink="https://zoca.es/pt-pt/produto/p2-pt-2/",
                    localized_post_status="publish",
                    alias_type="wpml_translation",
                    verification_method="wpml_trid_db_snapshot",
                    provenance="wpml_trid:20:post:3002",
                ),
            ),
        )
        res_partial = await loc_svc.sync_snapshot(partial_snap)
        assert res_partial.records_created == 1
        assert res_partial.records_deactivated == 0

        # 5. Conflict in incoming snapshot rolls back transaction & records failed run
        conflict_snap = LocalizationSnapshot(
            schema_version=1,
            source_code="zoca_woocommerce",
            snapshot_id="snap-conflict",
            snapshot_mode="partial",
            allowed_hosts=("zoca.es",),
            primary_products=(),
            translations=(
                VerifiedTranslationEntry(
                    primary_external_id="1001",
                    wpml_trid="10",
                    language_code="it",
                    localized_post_id="4001",
                    localized_permalink="https://zoca.es/it/producto/shared-slug/",
                    localized_post_status="publish",
                    alias_type="wpml_translation",
                    verification_method="wpml_trid_db_snapshot",
                    provenance="wpml_trid:10:post:4001",
                ),
                VerifiedTranslationEntry(
                    primary_external_id="1002",
                    wpml_trid="20",
                    language_code="it",
                    localized_post_id="4002",
                    localized_permalink="https://zoca.es/it/producto/shared-slug/",
                    localized_post_status="publish",
                    alias_type="wpml_translation",
                    verification_method="wpml_trid_db_snapshot",
                    provenance="wpml_trid:20:post:4002",
                ),
            ),
        )
        with pytest.raises(GscConflictError):
            await loc_svc.sync_snapshot(conflict_snap)

        # 6. Complete snapshot without pt-pt deactivates stale pt-pt, preserves historical_redirect
        snap_complete_2 = LocalizationSnapshot(
            schema_version=1,
            source_code="zoca_woocommerce",
            snapshot_id="snap-complete-2",
            snapshot_mode="complete",
            allowed_hosts=("zoca.es", "zoca-local.ddev.site"),
            primary_products=snap1.primary_products,
            translations=snap1.translations[:2],
        )
        res_complete_2 = await loc_svc.sync_snapshot(snap_complete_2)
        assert res_complete_2.records_deactivated == 1
        assert res_complete_2.records_unchanged == 2

        async with db.session_factory() as session:
            hist = await session.scalar(
                select(SourceProductUrlAliasModel).where(
                    SourceProductUrlAliasModel.normalized_path == "/producto/old-p1-es-1/"
                )
            )
            assert hist is not None and hist.is_active is True

        # 7. Verify GSC resolves direct es + fr translation + en display fallback without altering
        # raw GSC facts
        prop_cfg = GscPropertyConfig(
            property_code="zoca-gsc",
            display_name="Zoca",
            site_url="https://zoca.es/",
            canonical_hosts=("zoca.es",),
            snapshot_hosts=("zoca-local.ddev.site",),
            eligible_source_codes=("zoca_woocommerce",),
        )
        raw_rows = (
            GscReportRowInput(
                report_date=date(2026, 11, 9),
                raw_page_url="https://zoca.es/producto/p1-es-1/",
                clicks=3,
                impressions=30,
                reported_position=Decimal("3.0000"),
            ),
            GscReportRowInput(
                report_date=date(2026, 11, 9),
                raw_page_url="https://zoca.es/fr/produit/p1-fr-1/",
                clicks=2,
                impressions=20,
                reported_position=Decimal("5.0000"),
            ),
            GscReportRowInput(
                report_date=date(2026, 11, 9),
                raw_page_url="https://zoca.es/en/producto/p1-es-1/",
                clicks=1,
                impressions=10,
                reported_position=Decimal("7.0000"),
            ),
        )
        await GscReportSyncService(
            client=_StaticGscClient(raw_rows),
            ingestion_repository=gsc_repo,
        ).sync_report(prop_cfg, date_start=date(2026, 11, 9), date_end=date(2026, 11, 9))

        from product_intelligence.domain.auth import PrincipalContext

        q_svc = GscQueryService(
            SqlAlchemyGscQueryRepository(db.session_factory),
            default_principal=PrincipalContext.full_readonly_for_tests(),
        )
        prods = await q_svc.list_products(
            property_code="zoca-gsc",
            date_from=date(2026, 11, 9),
            date_to=date(2026, 11, 9),
        )
        assert prods.total == 1
        assert prods.items[0].canonical_product_id == c1_id
        assert prods.items[0].clicks == 6
        assert prods.items[0].impressions == 60
        assert sorted(prods.items[0].matched_languages) == ["en", "es", "fr"]
        assert prods.items[0].translated_languages == ("es", "fr")
        assert prods.items[0].fallback_languages == ("en",)

        # 8. Historical URL ownership safeguard (V1):
        # 8a. Partial snapshot attempting to reuse active /fr/produit/p1-fr-1/ for 1002 fails.
        reuse_conflict = LocalizationSnapshot(
            schema_version=1,
            source_code="zoca_woocommerce",
            snapshot_id="snap-reuse-conflict",
            snapshot_mode="partial",
            allowed_hosts=("zoca.es",),
            primary_products=(),
            translations=(
                VerifiedTranslationEntry(
                    primary_external_id="1002",
                    wpml_trid="20",
                    language_code="fr",
                    localized_post_id="2002",
                    localized_permalink="https://zoca.es/fr/produit/p1-fr-1/",
                    localized_post_status="publish",
                    alias_type="wpml_translation",
                    verification_method="wpml_trid_db_snapshot",
                    provenance="wpml_trid:20:post:2002",
                ),
            ),
        )
        with pytest.raises(GscConflictError):
            await loc_svc.sync_snapshot(reuse_conflict)

        # 8b. Complete snapshot attempting to reassign /fr/produit/p1-fr-1/ from 1001 to 1002
        # is ALSO rejected, rolling back atomically and recording a failed conflict run.
        reassign_complete = LocalizationSnapshot(
            schema_version=1,
            source_code="zoca_woocommerce",
            snapshot_id="snap-reassign-complete",
            snapshot_mode="complete",
            allowed_hosts=("zoca.es", "zoca-local.ddev.site"),
            primary_products=snap1.primary_products,
            translations=(
                VerifiedTranslationEntry(
                    primary_external_id="1002",
                    wpml_trid="20",
                    language_code="fr",
                    localized_post_id="2002",
                    localized_permalink="https://zoca.es/fr/produit/p1-fr-1/",
                    localized_post_status="publish",
                    alias_type="wpml_translation",
                    verification_method="wpml_trid_db_snapshot",
                    provenance="wpml_trid:20:post:2002",
                ),
            ),
        )
        with pytest.raises(GscConflictError, match="URL ownership conflict"):
            await loc_svc.sync_snapshot(reassign_complete)

        # 8c. Reusing an INACTIVE historical URL (/pt-pt/produto/p2-pt-2/ deactivated in step 6)
        # for a different product (1001) is rejected in both partial and complete modes.
        inactive_reuse = LocalizationSnapshot(
            schema_version=1,
            source_code="zoca_woocommerce",
            snapshot_id="snap-inactive-reuse",
            snapshot_mode="partial",
            allowed_hosts=("zoca.es",),
            primary_products=(),
            translations=(
                VerifiedTranslationEntry(
                    primary_external_id="1001",
                    wpml_trid="10",
                    language_code="pt-pt",
                    localized_post_id="3001",
                    localized_permalink="https://zoca.es/pt-pt/produto/p2-pt-2/",
                    localized_post_status="publish",
                    alias_type="wpml_translation",
                    verification_method="wpml_trid_db_snapshot",
                    provenance="wpml_trid:10:post:3001",
                ),
            ),
        )
        with pytest.raises(GscConflictError, match="URL ownership conflict"):
            await loc_svc.sync_snapshot(inactive_reuse)

        # 8d. Dry-run reactivation previews update cleanly without persisting changes
        dry_preview = await loc_svc.sync_snapshot(partial_snap, dry_run=True)
        assert dry_preview.dry_run is True
        assert dry_preview.records_updated == 1

        # Confirm deactivated alias is still inactive until real run
        async with db.session_factory() as session:
            still_inactive = await session.scalar(
                select(SourceProductUrlAliasModel).where(
                    SourceProductUrlAliasModel.normalized_path == "/pt-pt/produto/p2-pt-2/"
                )
            )
            assert still_inactive is not None
            assert still_inactive.is_active is False

        # 8e. Reactivating that same URL for its ORIGINAL owner (1002) succeeds.
        reactivate_same_owner = await loc_svc.sync_snapshot(partial_snap)
        assert reactivate_same_owner.records_updated == 1

        # Verify failed conflict runs were audited and original attribution is intact
        async with db.session_factory() as session:
            failed_runs = (
                await session.scalars(
                    select(LocalizationSyncRunModel).where(
                        LocalizationSyncRunModel.status == "failed",
                        LocalizationSyncRunModel.records_conflicted == 1,
                    )
                )
            ).all()
            assert len(failed_runs) >= 3

        prods_after = await q_svc.list_products(
            property_code="zoca-gsc",
            date_from=date(2026, 11, 9),
            date_to=date(2026, 11, 9),
        )
        assert prods_after.total == 1
        assert prods_after.items[0].canonical_product_id == c1_id
        assert prods_after.items[0].clicks == 6
    finally:
        await db.dispose()
