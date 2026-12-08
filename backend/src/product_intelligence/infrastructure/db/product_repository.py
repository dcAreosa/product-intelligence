import json
import math
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import cast

from sqlalchemy import ColumnElement, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from product_intelligence.domain.categories import (
    CategoryHierarchyInput,
    CategoryHierarchyUpsertOutcome,
    NormalizedCategoryMetadata,
    PriceTaxBasis,
    PriceTaxBasisUpdateOutcome,
    SourceMetadataRepository,
)
from product_intelligence.domain.policies import DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS
from product_intelligence.domain.products import (
    CatalogDiffReport,
    IngestionSummary,
    NormalizedProductCategory,
    NormalizedProductInput,
    ProductImageBackfillReport,
    ProductIngestionRepository,
    ProductListItem,
    ProductListPage,
    ProductListQuery,
    ProductQueryRepository,
    ProductStatus,
    ProductType,
    SourceDescriptor,
    SourceSummary,
    StockStatus,
    compute_product_content_hash,
    extract_categories_from_payload,
    extract_primary_image_from_payload,
    normalize_media_host,
)
from product_intelligence.domain.sync import SyncExecutionFence
from product_intelligence.domain.woocommerce import (
    PayloadSanitationReport,
    sanitize_woocommerce_raw_payload,
)
from product_intelligence.infrastructure.db.models import (
    CanonicalProductModel,
    IngestionRunModel,
    SourceCategoryModel,
    SourceProductCategoryModel,
    SourceProductIdentifierHistoryModel,
    SourceProductModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.session import open_readonly_session
from product_intelligence.infrastructure.db.sync_fencing import verify_execution_fence


def _utc_now() -> datetime:
    return datetime.now(UTC)


async def sync_product_categories_for_records(
    session: AsyncSession,
    *,
    source_system_id: int,
    records: Sequence[tuple[int, tuple[NormalizedProductCategory, ...]]],
    now: datetime | None = None,
) -> None:
    """Sync source_categories & source_product_categories ONLY for provided product IDs.

    Never modifies category associations for products omitted from a partial batch.
    """
    if not records:
        return
    stamp = now or _utc_now()
    sp_ids = list({sp_id for sp_id, _ in records})

    cat_meta: dict[str, NormalizedProductCategory] = {}
    for _, cats in records:
        for cat in cats:
            existing_meta = cat_meta.get(cat.external_category_id)
            if existing_meta is None or (existing_meta.slug is None and cat.slug is not None):
                cat_meta[cat.external_category_id] = cat

    ext_to_cat_id: dict[str, int] = {}
    if cat_meta:
        upsert_rows = [
            {
                "source_system_id": source_system_id,
                "external_category_id": ext_id,
                "name": meta.name[:255],
                "slug": meta.slug[:255] if meta.slug is not None else None,
                "is_authoritative_id": meta.is_authoritative_id,
                "created_at": stamp,
                "updated_at": stamp,
            }
            for ext_id, meta in sorted(cat_meta.items())
        ]
        insert_cat = pg_insert(SourceCategoryModel).values(upsert_rows)
        await session.execute(
            insert_cat.on_conflict_do_update(
                constraint="uq_source_categories_source_ext_id",
                set_={
                    "name": insert_cat.excluded.name,
                    "slug": func.coalesce(
                        insert_cat.excluded.slug,
                        SourceCategoryModel.slug,
                    ),
                    "is_authoritative_id": insert_cat.excluded.is_authoritative_id,
                    "updated_at": stamp,
                },
            )
        )
        cat_rows = (
            await session.execute(
                select(SourceCategoryModel.id, SourceCategoryModel.external_category_id).where(
                    SourceCategoryModel.source_system_id == source_system_id,
                    SourceCategoryModel.external_category_id.in_(list(cat_meta.keys())),
                )
            )
        ).all()
        ext_to_cat_id = {str(row.external_category_id): int(row.id) for row in cat_rows}

    await session.execute(
        delete(SourceProductCategoryModel).where(
            SourceProductCategoryModel.source_product_id.in_(sp_ids)
        )
    )

    link_rows: list[dict[str, object]] = []
    seen_pairs: set[tuple[int, int]] = set()
    for sp_id, cats in records:
        for pos, cat in enumerate(cats):
            cat_id = ext_to_cat_id.get(cat.external_category_id)
            if cat_id is None:
                continue
            pair = (sp_id, cat_id)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            link_rows.append(
                {
                    "source_product_id": sp_id,
                    "source_category_id": cat_id,
                    "position": pos,
                    "is_primary": cat.is_primary or (pos == 0),
                }
            )
    if link_rows:
        await session.execute(pg_insert(SourceProductCategoryModel).values(link_rows))


def _merge_hosts(existing: Sequence[str] | None, additions: Sequence[str]) -> list[str]:
    merged: set[str] = {str(h).strip().lower() for h in (existing or ()) if str(h).strip()}
    for h in additions:
        cleaned = str(h).strip().lower()
        if cleaned:
            merged.add(cleaned)
    return sorted(merged)


def _norm_upper_sku(sku: str | None) -> str | None:
    if sku is None:
        return None
    cleaned = sku.strip()
    return cleaned.upper() if cleaned else None


def _classify_identifier_change(
    *,
    sku_before: str | None,
    sku_after: str | None,
    gtin_before: str | None,
    gtin_after: str | None,
    mpn_before: str | None,
    mpn_after: str | None,
    active_before: bool,
    active_after: bool,
) -> str | None:
    if sku_before != sku_after:
        if sku_before is not None and sku_after is None:
            return "sku_cleared"
        if (
            sku_before is not None
            and sku_after is not None
            and sku_before.upper() == sku_after.upper()
        ):
            return "case_changed"
        return "sku_changed"
    if not active_before and active_after:
        return "reactivated"
    if active_before and not active_after:
        return "deactivated"
    if gtin_before != gtin_after or mpn_before != mpn_after:
        return "gtin_mpn_changed"
    return None


def _detect_sku_conflict(
    *,
    sp_id: int,
    new_sku: str | None,
    old_sku: str | None,
    claimants_by_norm_sku: dict[str, set[int]],
    active_norm_sku_by_sp: dict[int, str],
    pre_batch_norm_sku_by_sp: dict[int, str | None],
    planned_norm_sku_by_sp: dict[int, str | None],
) -> tuple[str, dict[str, object] | None]:
    norm_new = _norm_upper_sku(new_sku)
    if norm_new is None:
        return "none", None
    other_claimants = claimants_by_norm_sku.get(norm_new, set()) - {sp_id}
    if not other_claimants:
        return "none", None

    norm_old = _norm_upper_sku(old_sku)
    is_swap = False
    if norm_old is not None and norm_old != norm_new:
        for oid in other_claimants:
            if pre_batch_norm_sku_by_sp.get(oid) == norm_new and (
                planned_norm_sku_by_sp.get(oid) == norm_old
                or active_norm_sku_by_sp.get(oid) == norm_old
            ):
                is_swap = True
                break
    if is_swap:
        status = "sku_swap"
    elif any(active_norm_sku_by_sp.get(oid) == norm_new for oid in other_claimants):
        status = "multi_product_collision"
    else:
        status = "reassignment_conflict"

    details: dict[str, object] = {
        "sku": new_sku,
        "normalized_sku": norm_new,
        "previous_sku": old_sku,
        "conflicting_source_product_ids": sorted(other_claimants),
    }
    return status, details


async def _get_or_create_source(
    session: AsyncSession,
    source: SourceDescriptor,
) -> SourceSystemModel:
    insert_stmt = (
        pg_insert(SourceSystemModel)
        .values(
            code=source.code,
            name=source.name,
            source_type=source.source_type,
            canonical_hosts=list(_merge_hosts((), source.canonical_hosts)),
            local_hosts=list(_merge_hosts((), source.local_hosts)),
            media_delivery_host=normalize_media_host(source.media_delivery_host),
        )
        .on_conflict_do_nothing(index_elements=["code"])
    )
    await session.execute(insert_stmt)
    stmt = select(SourceSystemModel).where(SourceSystemModel.code == source.code)
    row = (await session.execute(stmt)).scalar_one()
    row.name = source.name
    row.source_type = source.source_type
    if source.canonical_hosts:
        row.canonical_hosts = _merge_hosts(row.canonical_hosts, source.canonical_hosts)
    if source.local_hosts:
        row.local_hosts = _merge_hosts(row.local_hosts, source.local_hosts)
    if source.media_delivery_host is not None:
        row.media_delivery_host = normalize_media_host(source.media_delivery_host)
    return row


class SqlAlchemyProductIngestionRepository(ProductIngestionRepository, SourceMetadataRepository):
    """Transactional SQLAlchemy adapter for product ingestion."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def import_batch(
        self,
        source: SourceDescriptor,
        fixture_name: str,
        products: Sequence[NormalizedProductInput],
        *,
        records_skipped: int = 0,
        complete_scope: tuple[str, str] | None = None,
        fence: SyncExecutionFence | None = None,
    ) -> IngestionSummary:
        """Upsert normalized products in a single atomic transaction."""
        now = _utc_now()
        created_count = 0
        updated_count = 0
        unchanged_count = 0
        deactivated_count = 0
        identifier_conflicts = 0

        async with self._session_factory() as session, session.begin():
            await verify_execution_fence(session, fence)
            source_row = await _get_or_create_source(session, source)
            # Serialize concurrent imports for the same source system (namespace 1)
            await session.execute(
                text("SELECT pg_advisory_xact_lock(1, :lock_id)"),
                {"lock_id": source_row.id},
            )
            run = IngestionRunModel(
                source_system_id=source_row.id,
                fixture_name=fixture_name,
                status="running",
                records_total=len(products),
                records_created=0,
                records_updated=0,
                records_unchanged=0,
                records_skipped=records_skipped,
                started_at=now,
            )
            session.add(run)
            await session.flush()

            # Load existing products + append-only identifier claimants for this source
            all_src_sp_rows = (
                await session.execute(
                    select(
                        SourceProductModel.id,
                        SourceProductModel.external_id,
                        SourceProductModel.sku,
                        SourceProductModel.is_active,
                    ).where(SourceProductModel.source_system_id == source_row.id)
                )
            ).all()
            hist_sku_rows = (
                await session.execute(
                    select(
                        SourceProductIdentifierHistoryModel.source_product_id,
                        SourceProductIdentifierHistoryModel.sku,
                    ).where(
                        SourceProductIdentifierHistoryModel.source_system_id == source_row.id,
                        SourceProductIdentifierHistoryModel.sku.is_not(None),
                    )
                )
            ).all()

            claimants_by_norm_sku: dict[str, set[int]] = defaultdict(set)
            active_norm_sku_by_sp: dict[int, str] = {}
            pre_batch_norm_sku_by_sp: dict[int, str | None] = {}
            sp_id_by_ext: dict[str, int] = {}

            for sp_id_val, ext_val, sku_val, active_val in all_src_sp_rows:
                sp_id_int = int(sp_id_val)
                sp_id_by_ext[str(ext_val)] = sp_id_int
                norm_sku = _norm_upper_sku(sku_val)
                pre_batch_norm_sku_by_sp[sp_id_int] = norm_sku
                if norm_sku is not None:
                    claimants_by_norm_sku[norm_sku].add(sp_id_int)
                    if active_val:
                        active_norm_sku_by_sp[sp_id_int] = norm_sku

            for hist_sp_id, hist_sku in hist_sku_rows:
                norm_hist = _norm_upper_sku(hist_sku)
                if norm_hist is not None:
                    claimants_by_norm_sku[norm_hist].add(int(hist_sp_id))

            planned_norm_sku_by_sp: dict[int, str | None] = {
                sp_id_by_ext[item.external_id]: _norm_upper_sku(item.sku)
                for item in products
                if item.external_id in sp_id_by_ext
            }

            ext_ids = [item.external_id for item in products]
            existing_by_ext_id: dict[str, SourceProductModel] = {}
            if ext_ids:
                existing_stmt = select(SourceProductModel).where(
                    SourceProductModel.source_system_id == source_row.id,
                    SourceProductModel.external_id.in_(ext_ids),
                )
                existing_rows = (await session.execute(existing_stmt)).scalars().all()
                existing_by_ext_id = {row.external_id: row for row in existing_rows}

            created_category_pairs: list[
                tuple[SourceProductModel, tuple[NormalizedProductCategory, ...]]
            ] = []
            created_history_items: list[tuple[SourceProductModel, NormalizedProductInput]] = []
            updated_category_records: list[tuple[int, tuple[NormalizedProductCategory, ...]]] = []

            for item in products:
                resolved_cats = (
                    item.categories
                    if item.categories
                    else extract_categories_from_payload(
                        category_name=item.category_name,
                        raw_payload=item.raw_payload,
                    )
                )
                existing = existing_by_ext_id.get(item.external_id)
                if existing is None:
                    canonical = CanonicalProductModel(
                        canonical_slug=f"{source.code}-{item.external_id}",
                        title=item.title,
                        created_at=now,
                        updated_at=now,
                    )
                    session.add(canonical)
                    await session.flush()

                    sp_model = SourceProductModel(
                        source_system_id=source_row.id,
                        canonical_product_id=canonical.id,
                        last_imported_run_id=run.id,
                        external_id=item.external_id,
                        sku=item.sku,
                        gtin=item.gtin,
                        mpn=item.mpn,
                        dcatalogo_id=item.dcatalogo_id,
                        parent_external_id=item.parent_external_id,
                        variant_attributes=item.variant_attributes,
                        language_code=item.language_code,
                        catalog_visibility=item.catalog_visibility,
                        title=item.title,
                        description=item.description,
                        short_description=item.short_description,
                        status=item.status,
                        product_type=item.product_type,
                        price_amount=item.price_amount,
                        regular_price_amount=item.regular_price_amount,
                        sale_price_amount=item.sale_price_amount,
                        currency=item.currency,
                        stock_status=item.stock_status,
                        stock_quantity=item.stock_quantity,
                        manage_stock=item.manage_stock,
                        virtual=item.virtual,
                        downloadable=item.downloadable,
                        attributes=item.attributes,
                        category_name=item.category_name,
                        permalink=item.permalink,
                        primary_image_url=item.primary_image_url,
                        primary_thumbnail_url=item.primary_thumbnail_url,
                        primary_image_alt=item.primary_image_alt,
                        primary_image_external_id=item.primary_image_external_id,
                        source_modified_at=item.source_modified_at,
                        is_active=item.is_active,
                        content_hash=item.content_hash,
                        raw_payload=dict(item.raw_payload),
                        first_seen_at=now,
                        last_seen_at=now,
                    )
                    session.add(sp_model)
                    created_category_pairs.append((sp_model, resolved_cats))
                    created_history_items.append((sp_model, item))
                    created_count += 1
                    continue

                existing.last_seen_at = now
                existing.last_imported_run_id = run.id
                if (
                    existing.content_hash == item.content_hash
                    and existing.is_active == item.is_active
                ):
                    if existing.primary_image_url != item.primary_image_url:
                        existing.primary_image_url = item.primary_image_url
                    if existing.primary_thumbnail_url != item.primary_thumbnail_url:
                        existing.primary_thumbnail_url = item.primary_thumbnail_url
                    unchanged_count += 1
                    continue

                change_kind = _classify_identifier_change(
                    sku_before=existing.sku,
                    sku_after=item.sku,
                    gtin_before=existing.gtin,
                    gtin_after=item.gtin,
                    mpn_before=existing.mpn,
                    mpn_after=item.mpn,
                    active_before=existing.is_active,
                    active_after=item.is_active,
                )
                if change_kind is not None:
                    conflict_status = "none"
                    conflict_details: dict[str, object] | None = None
                    if change_kind in (
                        "sku_changed",
                        "case_changed",
                        "reactivated",
                    ):
                        conflict_status, conflict_details = _detect_sku_conflict(
                            sp_id=existing.id,
                            new_sku=item.sku,
                            old_sku=existing.sku,
                            claimants_by_norm_sku=claimants_by_norm_sku,
                            active_norm_sku_by_sp=active_norm_sku_by_sp,
                            pre_batch_norm_sku_by_sp=pre_batch_norm_sku_by_sp,
                            planned_norm_sku_by_sp=planned_norm_sku_by_sp,
                        )
                        if conflict_status != "none":
                            identifier_conflicts += 1
                    norm_new = _norm_upper_sku(item.sku)
                    if norm_new is not None:
                        claimants_by_norm_sku[norm_new].add(existing.id)
                        if item.is_active:
                            active_norm_sku_by_sp[existing.id] = norm_new
                        else:
                            active_norm_sku_by_sp.pop(existing.id, None)
                    else:
                        active_norm_sku_by_sp.pop(existing.id, None)

                    session.add(
                        SourceProductIdentifierHistoryModel(
                            source_system_id=source_row.id,
                            source_product_id=existing.id,
                            external_id=item.external_id,
                            sku=item.sku,
                            gtin=item.gtin,
                            mpn=item.mpn,
                            is_active=item.is_active,
                            change_kind=change_kind,
                            conflict_status=conflict_status,
                            conflict_details=conflict_details,
                            ingestion_run_id=run.id,
                            observed_at=now,
                        )
                    )

                existing.sku = item.sku
                existing.gtin = item.gtin
                existing.mpn = item.mpn
                existing.dcatalogo_id = item.dcatalogo_id
                existing.parent_external_id = item.parent_external_id
                existing.variant_attributes = item.variant_attributes
                existing.language_code = item.language_code
                existing.catalog_visibility = item.catalog_visibility
                existing.title = item.title
                existing.description = item.description
                existing.short_description = item.short_description
                existing.status = item.status
                existing.product_type = item.product_type
                existing.price_amount = item.price_amount
                existing.regular_price_amount = item.regular_price_amount
                existing.sale_price_amount = item.sale_price_amount
                existing.currency = item.currency
                existing.stock_status = item.stock_status
                existing.stock_quantity = item.stock_quantity
                existing.manage_stock = item.manage_stock
                existing.virtual = item.virtual
                existing.downloadable = item.downloadable
                existing.attributes = item.attributes
                existing.category_name = item.category_name
                existing.permalink = item.permalink
                existing.primary_image_url = item.primary_image_url
                existing.primary_thumbnail_url = item.primary_thumbnail_url
                existing.primary_image_alt = item.primary_image_alt
                existing.primary_image_external_id = item.primary_image_external_id
                existing.source_modified_at = item.source_modified_at
                existing.is_active = item.is_active
                existing.content_hash = item.content_hash
                existing.raw_payload = dict(item.raw_payload)
                updated_category_records.append((existing.id, resolved_cats))
                updated_count += 1

            if created_category_pairs:
                await session.flush()

            for sp_model, item in created_history_items:
                conflict_status, conflict_details = _detect_sku_conflict(
                    sp_id=sp_model.id,
                    new_sku=item.sku,
                    old_sku=None,
                    claimants_by_norm_sku=claimants_by_norm_sku,
                    active_norm_sku_by_sp=active_norm_sku_by_sp,
                    pre_batch_norm_sku_by_sp=pre_batch_norm_sku_by_sp,
                    planned_norm_sku_by_sp=planned_norm_sku_by_sp,
                )
                if conflict_status != "none":
                    identifier_conflicts += 1
                norm_new = _norm_upper_sku(item.sku)
                if norm_new is not None:
                    claimants_by_norm_sku[norm_new].add(sp_model.id)
                    if item.is_active:
                        active_norm_sku_by_sp[sp_model.id] = norm_new
                session.add(
                    SourceProductIdentifierHistoryModel(
                        source_system_id=source_row.id,
                        source_product_id=sp_model.id,
                        external_id=item.external_id,
                        sku=item.sku,
                        gtin=item.gtin,
                        mpn=item.mpn,
                        is_active=item.is_active,
                        change_kind="initial",
                        conflict_status=conflict_status,
                        conflict_details=conflict_details,
                        ingestion_run_id=run.id,
                        observed_at=now,
                    )
                )

            category_sync_records = [
                (sp_model.id, cats) for sp_model, cats in created_category_pairs
            ] + updated_category_records
            if category_sync_records:
                await sync_product_categories_for_records(
                    session,
                    source_system_id=source_row.id,
                    records=category_sync_records,
                    now=now,
                )

            if complete_scope is not None:
                scope_type, scope_lang = complete_scope
                seen_set = set(ext_ids)
                absent_stmt = select(SourceProductModel).where(
                    SourceProductModel.source_system_id == source_row.id,
                    SourceProductModel.product_type == scope_type,
                    SourceProductModel.language_code == scope_lang,
                    SourceProductModel.is_active.is_(True),
                )
                if seen_set:
                    absent_stmt = absent_stmt.where(SourceProductModel.external_id.notin_(seen_set))
                absent_rows = (await session.execute(absent_stmt)).scalars().all()
                for row in absent_rows:
                    row.is_active = False
                    row.last_imported_run_id = run.id
                    active_norm_sku_by_sp.pop(row.id, None)
                    session.add(
                        SourceProductIdentifierHistoryModel(
                            source_system_id=source_row.id,
                            source_product_id=row.id,
                            external_id=row.external_id,
                            sku=row.sku,
                            gtin=row.gtin,
                            mpn=row.mpn,
                            is_active=False,
                            change_kind="deactivated",
                            conflict_status="none",
                            conflict_details=None,
                            ingestion_run_id=run.id,
                            observed_at=now,
                        )
                    )
                    deactivated_count += 1

            finished = _utc_now()
            run.status = "succeeded"
            run.records_created = created_count
            run.records_updated = updated_count
            run.records_unchanged = unchanged_count
            run.records_skipped = records_skipped
            run.finished_at = finished

            return IngestionSummary(
                run_id=run.id,
                source_code=source.code,
                status="succeeded",
                records_total=len(products),
                records_created=created_count,
                records_updated=updated_count,
                records_unchanged=unchanged_count,
                records_skipped=records_skipped,
                records_deactivated=deactivated_count,
                identifier_conflicts=identifier_conflicts,
            )

    async def preview_import_diff(
        self,
        source_code: str,
        products: Sequence[NormalizedProductInput],
        *,
        complete_scope: tuple[str, str] | None = None,
    ) -> CatalogDiffReport:
        """Compute read-only catalog diff against persisted records without mutating DB."""
        async with self._session_factory() as session:
            source_row = await session.scalar(
                select(SourceSystemModel).where(SourceSystemModel.code == source_code)
            )
            if source_row is None:
                return CatalogDiffReport(
                    source_code=source_code,
                    incoming_total=len(products),
                    created_external_ids=tuple(p.external_id for p in products),
                    changed_external_ids=(),
                    unchanged_external_ids=(),
                    deactivated_candidate_external_ids=(),
                    missing_existing_external_ids=(),
                    dry_run=True,
                )

            existing_rows = (
                await session.execute(
                    select(
                        SourceProductModel.external_id,
                        SourceProductModel.content_hash,
                        SourceProductModel.is_active,
                        SourceProductModel.product_type,
                        SourceProductModel.language_code,
                    ).where(SourceProductModel.source_system_id == source_row.id)
                )
            ).all()
            existing_map = {r.external_id: r for r in existing_rows}
            seen_ids: set[str] = set()
            created_ids: list[str] = []
            changed_ids: list[str] = []
            unchanged_ids: list[str] = []

            for item in products:
                seen_ids.add(item.external_id)
                existing = existing_map.get(item.external_id)
                if existing is None:
                    created_ids.append(item.external_id)
                elif (
                    existing.content_hash == item.content_hash
                    and bool(existing.is_active) == item.is_active
                ):
                    unchanged_ids.append(item.external_id)
                else:
                    changed_ids.append(item.external_id)

            missing_active = sorted(
                r.external_id
                for r in existing_rows
                if bool(r.is_active) and r.external_id not in seen_ids
            )
            deactivated_candidates: list[str] = []
            if complete_scope is not None:
                scope_type, scope_lang = complete_scope
                deactivated_candidates = sorted(
                    r.external_id
                    for r in existing_rows
                    if bool(r.is_active)
                    and r.product_type == scope_type
                    and (r.language_code or "").lower() == scope_lang.lower()
                    and r.external_id not in seen_ids
                )

            return CatalogDiffReport(
                source_code=source_code,
                incoming_total=len(products),
                created_external_ids=tuple(created_ids),
                changed_external_ids=tuple(changed_ids),
                unchanged_external_ids=tuple(unchanged_ids),
                deactivated_candidate_external_ids=tuple(deactivated_candidates),
                missing_existing_external_ids=tuple(missing_active),
                dry_run=True,
            )

    async def record_failed_run(
        self,
        source: SourceDescriptor,
        fixture_name: str,
        total_records: int,
        error_summary: str,
    ) -> int:
        """Persist a failed ingestion run in a clean, independent transaction."""
        now = _utc_now()
        async with self._session_factory() as session, session.begin():
            source_row = await _get_or_create_source(session, source)
            # Serialize concurrent imports for the same source system (namespace 1)
            await session.execute(
                text("SELECT pg_advisory_xact_lock(1, :lock_id)"),
                {"lock_id": source_row.id},
            )
            run = IngestionRunModel(
                source_system_id=source_row.id,
                fixture_name=fixture_name,
                status="failed",
                records_total=total_records,
                records_created=0,
                records_updated=0,
                records_unchanged=0,
                records_rejected=total_records,
                error_summary=error_summary,
                started_at=now,
                finished_at=now,
            )
            session.add(run)
            await session.flush()
            return run.id

    async def backfill_product_images(
        self,
        *,
        source_code: str | None = None,
        dry_run: bool = True,
        batch_size: int = 500,
    ) -> ProductImageBackfillReport:
        """Idempotently extract normalized primary image columns from stored raw_payloads.

        Preserves raw_payload, historical snapshots, ingestion_runs, identifier history,
        canonical links, first_seen_at, last_seen_at, and source_modified_at.
        Automatically keeps content_hash consistent with normal ingestion.
        """
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1")

        async with open_readonly_session(self._session_factory) as ro_session:
            src_stmt = select(SourceSystemModel).order_by(SourceSystemModel.code.asc())
            if source_code is not None:
                src_stmt = src_stmt.where(SourceSystemModel.code == source_code)
            sources = list((await ro_session.execute(src_stmt)).scalars().all())
            if source_code is not None and not sources:
                raise LookupError(f"Source system '{source_code}' was not found.")
            source_specs = [
                (
                    s.id,
                    s.code,
                    s.source_type,
                    tuple(str(h).strip().lower() for h in (s.local_hosts or ()) if str(h).strip()),
                    normalize_media_host(s.media_delivery_host),
                )
                for s in sources
            ]

        eligible_count = 0
        populated_count = 0
        unchanged_count = 0
        missing_count = 0
        invalid_count = 0
        failed_count = 0
        cleared_count = 0
        hashes_updated_count = 0

        for src_id, _src_code, src_type, local_hosts, media_delivery_host in source_specs:
            last_id = 0
            while True:
                if dry_run:
                    async with open_readonly_session(self._session_factory) as session:
                        batch = list(
                            (
                                await session.execute(
                                    select(SourceProductModel)
                                    .where(
                                        SourceProductModel.source_system_id == src_id,
                                        SourceProductModel.id > last_id,
                                    )
                                    .order_by(SourceProductModel.id.asc())
                                    .limit(batch_size)
                                )
                            )
                            .scalars()
                            .all()
                        )
                        if not batch:
                            break
                        for sp in batch:
                            last_id = sp.id
                            eligible_count += 1
                            try:
                                raw_map = sp.raw_payload
                                extracted, status = extract_primary_image_from_payload(
                                    raw_map,
                                    local_hosts=local_hosts,
                                    media_delivery_host=media_delivery_host,
                                )
                                if status == "missing":
                                    missing_count += 1
                                elif status == "invalid":
                                    invalid_count += 1

                                cats = (
                                    extract_categories_from_payload(
                                        category_name=None,
                                        raw_payload=raw_map,
                                    )
                                    if src_type == "woocommerce_rest"
                                    else ()
                                )
                                new_hash = compute_product_content_hash(
                                    sku=sp.sku,
                                    gtin=sp.gtin,
                                    mpn=sp.mpn,
                                    dcatalogo_id=sp.dcatalogo_id,
                                    parent_external_id=sp.parent_external_id,
                                    variant_attributes=sp.variant_attributes,
                                    title=sp.title,
                                    status=cast(ProductStatus, sp.status),
                                    product_type=cast(ProductType, sp.product_type),
                                    price_amount=sp.price_amount,
                                    regular_price_amount=sp.regular_price_amount,
                                    sale_price_amount=sp.sale_price_amount,
                                    currency=sp.currency,
                                    stock_status=cast(StockStatus, sp.stock_status),
                                    stock_quantity=sp.stock_quantity,
                                    manage_stock=sp.manage_stock,
                                    virtual=sp.virtual,
                                    downloadable=sp.downloadable,
                                    language_code=sp.language_code,
                                    catalog_visibility=sp.catalog_visibility,
                                    description=sp.description,
                                    short_description=sp.short_description,
                                    attributes=sp.attributes,
                                    source_modified_at=sp.source_modified_at,
                                    is_active=sp.is_active,
                                    category_name=sp.category_name,
                                    categories=cats,
                                    permalink=sp.permalink,
                                    primary_image_url=extracted.image_url,
                                    primary_thumbnail_url=extracted.thumbnail_url,
                                    primary_image_alt=extracted.alt,
                                    primary_image_external_id=extracted.external_id,
                                    local_hosts=local_hosts,
                                    media_delivery_host=media_delivery_host,
                                )
                                fields_changed = (
                                    sp.primary_image_url != extracted.image_url
                                    or sp.primary_thumbnail_url != extracted.thumbnail_url
                                    or sp.primary_image_alt != extracted.alt
                                    or sp.primary_image_external_id != extracted.external_id
                                )
                                hash_changed = sp.content_hash != new_hash
                                if not fields_changed and not hash_changed:
                                    unchanged_count += 1
                                else:
                                    if status == "populated":
                                        populated_count += 1
                                    elif fields_changed:
                                        cleared_count += 1
                                    if hash_changed:
                                        hashes_updated_count += 1
                            except Exception:
                                failed_count += 1
                else:
                    async with self._session_factory() as session, session.begin():
                        batch = list(
                            (
                                await session.execute(
                                    select(SourceProductModel)
                                    .where(
                                        SourceProductModel.source_system_id == src_id,
                                        SourceProductModel.id > last_id,
                                    )
                                    .order_by(SourceProductModel.id.asc())
                                    .limit(batch_size)
                                )
                            )
                            .scalars()
                            .all()
                        )
                        if not batch:
                            break
                        for sp in batch:
                            last_id = sp.id
                            eligible_count += 1
                            try:
                                raw_map = sp.raw_payload
                                extracted, status = extract_primary_image_from_payload(
                                    raw_map,
                                    local_hosts=local_hosts,
                                    media_delivery_host=media_delivery_host,
                                )
                                if status == "missing":
                                    missing_count += 1
                                elif status == "invalid":
                                    invalid_count += 1

                                cats = (
                                    extract_categories_from_payload(
                                        category_name=None,
                                        raw_payload=raw_map,
                                    )
                                    if src_type == "woocommerce_rest"
                                    else ()
                                )
                                new_hash = compute_product_content_hash(
                                    sku=sp.sku,
                                    gtin=sp.gtin,
                                    mpn=sp.mpn,
                                    dcatalogo_id=sp.dcatalogo_id,
                                    parent_external_id=sp.parent_external_id,
                                    variant_attributes=sp.variant_attributes,
                                    title=sp.title,
                                    status=cast(ProductStatus, sp.status),
                                    product_type=cast(ProductType, sp.product_type),
                                    price_amount=sp.price_amount,
                                    regular_price_amount=sp.regular_price_amount,
                                    sale_price_amount=sp.sale_price_amount,
                                    currency=sp.currency,
                                    stock_status=cast(StockStatus, sp.stock_status),
                                    stock_quantity=sp.stock_quantity,
                                    manage_stock=sp.manage_stock,
                                    virtual=sp.virtual,
                                    downloadable=sp.downloadable,
                                    language_code=sp.language_code,
                                    catalog_visibility=sp.catalog_visibility,
                                    description=sp.description,
                                    short_description=sp.short_description,
                                    attributes=sp.attributes,
                                    source_modified_at=sp.source_modified_at,
                                    is_active=sp.is_active,
                                    category_name=sp.category_name,
                                    categories=cats,
                                    permalink=sp.permalink,
                                    primary_image_url=extracted.image_url,
                                    primary_thumbnail_url=extracted.thumbnail_url,
                                    primary_image_alt=extracted.alt,
                                    primary_image_external_id=extracted.external_id,
                                    local_hosts=local_hosts,
                                    media_delivery_host=media_delivery_host,
                                )
                                fields_changed = (
                                    sp.primary_image_url != extracted.image_url
                                    or sp.primary_thumbnail_url != extracted.thumbnail_url
                                    or sp.primary_image_alt != extracted.alt
                                    or sp.primary_image_external_id != extracted.external_id
                                )
                                hash_changed = sp.content_hash != new_hash
                                if not fields_changed and not hash_changed:
                                    unchanged_count += 1
                                    continue

                                sp.primary_image_url = extracted.image_url
                                sp.primary_thumbnail_url = extracted.thumbnail_url
                                sp.primary_image_alt = extracted.alt
                                sp.primary_image_external_id = extracted.external_id
                                sp.content_hash = new_hash

                                if status == "populated":
                                    populated_count += 1
                                elif fields_changed:
                                    cleared_count += 1
                                if hash_changed:
                                    hashes_updated_count += 1
                            except Exception:
                                failed_count += 1

        return ProductImageBackfillReport(
            source_codes=tuple(code for _, code, _, _, _ in source_specs),
            dry_run=dry_run,
            eligible_count=eligible_count,
            populated_count=populated_count,
            unchanged_count=unchanged_count,
            missing_count=missing_count,
            invalid_count=invalid_count,
            failed_count=failed_count,
            cleared_count=cleared_count,
            hashes_updated_count=hashes_updated_count,
        )

    async def sanitize_woocommerce_raw_payloads(
        self,
        *,
        source_code: str,
        dry_run: bool = True,
        batch_size: int = 200,
    ) -> PayloadSanitationReport:
        """Idempotently sanitize stored WooCommerce raw_payload JSON via explicit allowlist.

        Updates ONLY ``source_products.raw_payload`` for the specified WooCommerce source.
        Preserves all structured columns, ``content_hash``, ``source_modified_at``,
        ``last_seen_at``, canonical links, URL aliases, and analytical facts.
        """
        cleaned_source = source_code.strip()
        if not cleaned_source:
            raise ValueError("source_code is required for WooCommerce payload sanitation.")
        if batch_size < 1 or batch_size > 1000:
            raise ValueError("batch_size must be between 1 and 1000.")

        async with self._session_factory() as session:
            src = (
                await session.execute(
                    select(SourceSystemModel).where(SourceSystemModel.code == cleaned_source)
                )
            ).scalar_one_or_none()
            if src is None:
                raise LookupError(f"Source system '{cleaned_source}' does not exist.")
            if src.source_type not in ("woocommerce", "woocommerce_rest"):
                raise ValueError(
                    f"Source '{cleaned_source}' has source_type='{src.source_type}', "
                    "expected 'woocommerce' or 'woocommerce_rest'."
                )
            src_id = src.id

        scanned = 0
        eligible = 0
        updated = 0
        unchanged = 0
        bytes_before = 0
        bytes_after = 0
        removed_top_keys: dict[str, int] = {}
        removed_meta_keys: dict[str, int] = {}

        last_id = 0
        while True:
            async with self._session_factory() as session, session.begin():
                if not dry_run:
                    # Serialize per-batch sanitation against concurrent imports for this source.
                    await session.execute(
                        text("SELECT pg_advisory_xact_lock(1, :lock_id)"),
                        {"lock_id": src_id},
                    )
                rows = (
                    await session.execute(
                        select(SourceProductModel.id, SourceProductModel.raw_payload)
                        .where(
                            SourceProductModel.source_system_id == src_id,
                            SourceProductModel.id > last_id,
                        )
                        .order_by(SourceProductModel.id.asc())
                        .limit(batch_size)
                    )
                ).all()
                if not rows:
                    break

                pending_updates: list[tuple[int, dict[str, object]]] = []
                for sp_id_raw, raw_payload_obj in rows:
                    sp_id = int(sp_id_raw)
                    last_id = sp_id
                    scanned += 1
                    current_payload: dict[str, object] = (
                        cast(dict[str, object], raw_payload_obj)
                        if isinstance(raw_payload_obj, dict)
                        else {}
                    )
                    sanitized = sanitize_woocommerce_raw_payload(current_payload)

                    before_len = len(
                        json.dumps(
                            current_payload, ensure_ascii=False, separators=(",", ":")
                        ).encode("utf-8")
                    )
                    after_len = len(
                        json.dumps(sanitized, ensure_ascii=False, separators=(",", ":")).encode(
                            "utf-8"
                        )
                    )
                    bytes_before += before_len
                    bytes_after += after_len

                    for k in current_payload:
                        if k not in sanitized:
                            removed_top_keys[k] = removed_top_keys.get(k, 0) + 1
                    raw_meta = current_payload.get("meta_data")
                    if isinstance(raw_meta, list):
                        for entry in cast(list[object], raw_meta):
                            if isinstance(entry, dict):
                                entry_map = cast(dict[str, object], entry)
                                mkey = entry_map.get("key")
                                if isinstance(mkey, str) and mkey.strip():
                                    mk = mkey.strip()
                                    removed_meta_keys[mk] = removed_meta_keys.get(mk, 0) + 1

                    if sanitized == current_payload:
                        unchanged += 1
                    else:
                        eligible += 1
                        pending_updates.append((sp_id, sanitized))

                if not dry_run and pending_updates:
                    for sp_id, sanitized in pending_updates:
                        await session.execute(
                            update(SourceProductModel)
                            .where(
                                SourceProductModel.id == sp_id,
                                SourceProductModel.source_system_id == src_id,
                            )
                            .values(raw_payload=sanitized)
                        )
                        updated += 1

        return PayloadSanitationReport(
            source_code=cleaned_source,
            dry_run=dry_run,
            scanned_products=scanned,
            eligible_products=eligible,
            updated_products=updated,
            unchanged_products=unchanged,
            bytes_before=bytes_before,
            bytes_after=bytes_after,
            bytes_saved=max(0, bytes_before - bytes_after),
            removed_top_level_key_counts=dict(
                sorted(removed_top_keys.items(), key=lambda kv: (-kv[1], kv[0]))
            ),
            removed_meta_key_counts=dict(
                sorted(removed_meta_keys.items(), key=lambda kv: (-kv[1], kv[0]))
            ),
        )

    async def upsert_source_categories_hierarchy(
        self,
        source_code: str,
        categories: Sequence[NormalizedCategoryMetadata],
        *,
        dry_run: bool = False,
        synced_at: datetime | None = None,
        fence: SyncExecutionFence | None = None,
    ) -> CategoryHierarchyUpsertOutcome:
        """Upsert authoritative source-scoped category hierarchy metadata without deleting rows."""
        cleaned_source = source_code.strip()
        if not cleaned_source:
            raise ValueError("source_code must not be empty.")
        stamp = synced_at or _utc_now()

        async with self._session_factory() as session, session.begin():
            if not dry_run:
                await verify_execution_fence(session, fence)
            src = await session.scalar(
                select(SourceSystemModel).where(SourceSystemModel.code == cleaned_source)
            )
            if src is None:
                raise LookupError(f"Source system '{cleaned_source}' not found.")

            if not dry_run:
                await session.execute(
                    text("SELECT pg_advisory_xact_lock(1, :lock_id)"),
                    {"lock_id": int(src.id)},
                )

            existing_rows = (
                await session.scalars(
                    select(SourceCategoryModel).where(
                        SourceCategoryModel.source_system_id == src.id
                    )
                )
            ).all()
            existing_by_ext: dict[str, SourceCategoryModel] = {
                str(r.external_category_id): r for r in existing_rows
            }

            ref_rows = (
                await session.execute(
                    select(SourceCategoryModel.external_category_id)
                    .join(
                        SourceProductCategoryModel,
                        SourceProductCategoryModel.source_category_id == SourceCategoryModel.id,
                    )
                    .where(SourceCategoryModel.source_system_id == src.id)
                    .distinct()
                )
            ).all()
            referenced_ext_ids = frozenset(str(r.external_category_id) for r in ref_rows)

            created_count = 0
            updated_count = 0
            unchanged_count = 0
            upsert_rows: list[dict[str, object]] = []
            projected_by_ext: dict[str, CategoryHierarchyInput] = {
                ext_id: CategoryHierarchyInput(
                    external_category_id=ext_id,
                    name=str(row.name),
                    parent_external_category_id=(
                        str(row.parent_external_category_id)
                        if row.parent_external_category_id is not None
                        else None
                    ),
                    hierarchy_synced_at=row.hierarchy_synced_at,
                )
                for ext_id, row in existing_by_ext.items()
            }

            for cat in sorted(categories, key=lambda c: c.external_category_id):
                ext_id = cat.external_category_id
                name = cat.name[:255]
                slug = cat.slug[:255] if cat.slug is not None else None
                parent_ext_id = (
                    cat.parent_external_category_id[:128]
                    if cat.parent_external_category_id is not None
                    else None
                )
                existing = existing_by_ext.get(ext_id)
                if existing is None:
                    created_count += 1
                else:
                    effective_slug = slug if slug is not None else existing.slug
                    changed = (
                        existing.name != name
                        or existing.slug != effective_slug
                        or existing.parent_external_category_id != parent_ext_id
                        or existing.hierarchy_synced_at is None
                        or existing.is_authoritative_id != cat.is_authoritative_id
                    )
                    if changed:
                        updated_count += 1
                    else:
                        unchanged_count += 1

                projected_by_ext[ext_id] = CategoryHierarchyInput(
                    external_category_id=ext_id,
                    name=name,
                    parent_external_category_id=parent_ext_id,
                    hierarchy_synced_at=stamp,
                )
                upsert_rows.append(
                    {
                        "source_system_id": src.id,
                        "external_category_id": ext_id,
                        "name": name,
                        "slug": slug,
                        "parent_external_category_id": parent_ext_id,
                        "hierarchy_synced_at": stamp,
                        "is_authoritative_id": cat.is_authoritative_id,
                        "created_at": stamp,
                        "updated_at": stamp,
                    }
                )

            if not dry_run and upsert_rows:
                insert_cat = pg_insert(SourceCategoryModel).values(upsert_rows)
                await session.execute(
                    insert_cat.on_conflict_do_update(
                        constraint="uq_source_categories_source_ext_id",
                        set_={
                            "name": insert_cat.excluded.name,
                            "slug": func.coalesce(
                                insert_cat.excluded.slug,
                                SourceCategoryModel.slug,
                            ),
                            "parent_external_category_id": (
                                insert_cat.excluded.parent_external_category_id
                            ),
                            "hierarchy_synced_at": insert_cat.excluded.hierarchy_synced_at,
                            "is_authoritative_id": insert_cat.excluded.is_authoritative_id,
                            "updated_at": stamp,
                        },
                    )
                )

            return CategoryHierarchyUpsertOutcome(
                created_count=created_count,
                updated_count=updated_count,
                unchanged_count=unchanged_count,
                all_source_categories=tuple(
                    projected_by_ext[k] for k in sorted(projected_by_ext.keys())
                ),
                referenced_external_category_ids=referenced_ext_ids,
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
        fence: SyncExecutionFence | None = None,
    ) -> PriceTaxBasisUpdateOutcome:
        """Persist verified source-level catalogue price tax basis without touching product runs.

        Preserves previously verified metadata when a subsequent probe fails or is denied
        (``price_tax_basis == 'unspecified'`` and ``verified_at is None``).
        When ``not allow_verified_flip`` and a previously verified source flips between
        ``tax_inclusive`` and ``tax_exclusive``, marks ``uncertain_pending_reconciliation``
        instead of silently relabeling unrefreshed catalogue price snapshots.
        """
        cleaned_source = source_code.strip()
        if not cleaned_source:
            raise ValueError("source_code must not be empty.")
        cleaned_prov = provenance.strip()[:255] if provenance and provenance.strip() else None

        async with self._session_factory() as session, session.begin():
            if not dry_run:
                await verify_execution_fence(session, fence)
            src = await session.scalar(
                select(SourceSystemModel).where(SourceSystemModel.code == cleaned_source)
            )
            if src is None:
                raise LookupError(f"Source system '{cleaned_source}' not found.")

            if not dry_run:
                await session.execute(
                    text("SELECT pg_advisory_xact_lock(1, :lock_id)"),
                    {"lock_id": int(src.id)},
                )

            previous_basis = cast(PriceTaxBasis, src.price_tax_basis)
            previous_prov = src.price_tax_basis_provenance

            # Do not erase previously verified metadata on a failed/denied verification attempt.
            if (
                price_tax_basis == "unspecified"
                and verified_at is None
                and previous_basis != "unspecified"
            ):
                return PriceTaxBasisUpdateOutcome(
                    changed=False,
                    preserved_existing=True,
                    previous_basis=previous_basis,
                    effective_basis=previous_basis,
                    effective_provenance=previous_prov,
                )

            effective_basis: PriceTaxBasis = price_tax_basis
            effective_prov = cleaned_prov
            if (
                not allow_verified_flip
                and previous_basis in ("tax_inclusive", "tax_exclusive")
                and price_tax_basis in ("tax_inclusive", "tax_exclusive")
                and price_tax_basis != previous_basis
            ):
                effective_basis = "uncertain_pending_reconciliation"
                effective_prov = (
                    f"pending_reconciliation: previous={previous_basis}, "
                    f"detected={price_tax_basis} ({cleaned_prov or 'source'})"
                )[:255]

            changed = (
                previous_basis != effective_basis
                or previous_prov != effective_prov
                or (src.price_tax_basis_verified_at is None) != (verified_at is None)
            )
            if not dry_run and (changed or verified_at is not None):
                src.price_tax_basis = effective_basis
                src.price_tax_basis_provenance = effective_prov
                src.price_tax_basis_verified_at = verified_at
            return PriceTaxBasisUpdateOutcome(
                changed=changed,
                preserved_existing=False,
                previous_basis=previous_basis,
                effective_basis=effective_basis,
                effective_provenance=effective_prov,
            )


class SqlAlchemyProductQueryRepository(ProductQueryRepository):
    """Read-only SQLAlchemy query adapter for source products."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        statement_timeout_ms: int | None = DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS,
    ) -> None:
        self._session_factory = session_factory
        self._statement_timeout_ms = statement_timeout_ms

    async def list_products(self, query: ProductListQuery) -> ProductListPage:
        """Query source products with filtering, deterministic sorting, and pagination."""
        if query.allowed_source_codes is not None and len(query.allowed_source_codes) == 0:
            return ProductListPage(
                items=[],
                total=0,
                page=query.page,
                page_size=query.page_size,
                total_pages=1,
                sources=[],
            )
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            base_stmt = (
                select(
                    SourceProductModel,
                    SourceSystemModel.code.label("source_code"),
                    SourceSystemModel.name.label("source_name"),
                    IngestionRunModel.finished_at.label("last_imported_at"),
                )
                .join(
                    SourceSystemModel,
                    SourceProductModel.source_system_id == SourceSystemModel.id,
                )
                .outerjoin(
                    IngestionRunModel,
                    SourceProductModel.last_imported_run_id == IngestionRunModel.id,
                )
            )

            filters: list[ColumnElement[bool]] = []
            if query.q:
                pattern = f"%{query.q.strip()}%"
                filters.append(
                    or_(
                        SourceProductModel.title.ilike(pattern),
                        SourceProductModel.sku.ilike(pattern),
                        SourceProductModel.external_id.ilike(pattern),
                    )
                )
            if query.status:
                filters.append(SourceProductModel.status == query.status)
            if query.source_code:
                filters.append(SourceSystemModel.code == query.source_code)
            if query.allowed_source_codes is not None:
                filters.append(SourceSystemModel.code.in_(query.allowed_source_codes))
            if query.stock_status:
                filters.append(SourceProductModel.stock_status == query.stock_status)

            if filters:
                base_stmt = base_stmt.where(*filters)

            count_stmt = select(func.count()).select_from(base_stmt.subquery())
            total = int((await session.execute(count_stmt)).scalar_one())

            total_pages = max(1, math.ceil(total / query.page_size)) if total > 0 else 1
            offset = (query.page - 1) * query.page_size

            paged_stmt = (
                base_stmt.order_by(
                    SourceProductModel.title.asc(),
                    SourceProductModel.id.asc(),
                )
                .offset(offset)
                .limit(query.page_size)
            )
            rows = (await session.execute(paged_stmt)).all()

            items = [
                ProductListItem(
                    id=row.SourceProductModel.id,
                    canonical_product_id=row.SourceProductModel.canonical_product_id,
                    source_code=row.source_code,
                    source_name=row.source_name,
                    external_id=row.SourceProductModel.external_id,
                    sku=row.SourceProductModel.sku,
                    gtin=row.SourceProductModel.gtin,
                    mpn=row.SourceProductModel.mpn,
                    parent_external_id=row.SourceProductModel.parent_external_id,
                    variant_attributes=row.SourceProductModel.variant_attributes,
                    title=row.SourceProductModel.title,
                    status=cast(ProductStatus, row.SourceProductModel.status),
                    product_type=cast(ProductType, row.SourceProductModel.product_type),
                    price_amount=row.SourceProductModel.price_amount,
                    currency=row.SourceProductModel.currency,
                    stock_status=cast(StockStatus, row.SourceProductModel.stock_status),
                    category_name=row.SourceProductModel.category_name,
                    permalink=row.SourceProductModel.permalink,
                    first_seen_at=row.SourceProductModel.first_seen_at,
                    last_seen_at=row.SourceProductModel.last_seen_at,
                    last_imported_at=row.last_imported_at,
                    primary_image_url=row.SourceProductModel.primary_image_url,
                    primary_thumbnail_url=row.SourceProductModel.primary_thumbnail_url,
                    primary_image_alt=row.SourceProductModel.primary_image_alt,
                    primary_image_external_id=row.SourceProductModel.primary_image_external_id,
                )
                for row in rows
            ]

            sources_stmt = select(SourceSystemModel).order_by(SourceSystemModel.name.asc())
            if query.allowed_source_codes is not None:
                sources_stmt = sources_stmt.where(
                    SourceSystemModel.code.in_(query.allowed_source_codes)
                )
            source_rows = (await session.execute(sources_stmt)).scalars().all()
            sources = [
                SourceSummary(code=s.code, name=s.name, source_type=s.source_type)
                for s in source_rows
            ]

            return ProductListPage(
                items=items,
                total=total,
                page=query.page,
                page_size=query.page_size,
                total_pages=total_pages,
                sources=sources,
            )
