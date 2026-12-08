"""SQLAlchemy read adapter for catalog identity, commercial rows, categories, and localization."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import exists, func, literal, or_, select
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncSession

from product_intelligence.domain.categories import (
    CategoryHierarchyInput,
    PriceTaxBasis,
    resolve_category_hierarchy,
)
from product_intelligence.domain.gsc import (
    GscAliasType,
    GscNotFoundError,
    GscValidationError,
    normalize_url_for_store,
)
from product_intelligence.domain.intelligence import (
    CategoryOption,
    CohortFilterCriteria,
    CohortKind,
    ComparisonProductTarget,
    IntelligenceSourceOption,
    LocalizedProductUrl,
    ProductScopeKind,
    SourceProductCommercialMember,
    UnifiedProductDetail,
)
from product_intelligence.domain.intelligence_calculations import (
    CohortPeerInput,
    summarize_wpml_language_coverage,
)
from product_intelligence.domain.intelligence_ports import (
    AnalyticalReadContext,
    CatalogIntelligenceReader,
    CohortResolvedContext,
    ExplorerCatalogProduct,
    ProductPerformanceScope,
    ResolvedComparisonTarget,
    SourceSystemInfo,
)
from product_intelligence.domain.quality import SourceFreshnessInput
from product_intelligence.infrastructure.db.intelligence.read_session import (
    require_sqlalchemy_context,
)
from product_intelligence.infrastructure.db.models import (
    CanonicalProductModel,
    GscPropertyModel,
    IngestionRunModel,
    LocalizationSyncRunModel,
    SourceCategoryModel,
    SourceProductCategoryModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)


def _collect_hosts(values: Sequence[str] | None) -> set[str]:
    if not values:
        return set()
    return {cleaned for h in values if (cleaned := h.strip().lower())}


class SqlAlchemyCatalogIntelligenceReader(CatalogIntelligenceReader):
    """Read-only SQLAlchemy adapter for catalog identity, explorer rows, and categories."""

    async def load_context_sources_and_categories(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str | None,
    ) -> tuple[
        tuple[IntelligenceSourceOption, ...],
        tuple[str, ...],
        tuple[CategoryOption, ...],
    ]:
        session = require_sqlalchemy_context(ctx).session
        src_rows = (
            await session.execute(
                select(
                    SourceSystemModel.id,
                    SourceSystemModel.code,
                    SourceSystemModel.name,
                    SourceSystemModel.source_type,
                    SourceSystemModel.price_tax_basis,
                    SourceSystemModel.price_tax_basis_provenance,
                    SourceSystemModel.price_tax_basis_verified_at,
                    func.count(SourceProductModel.id).label("product_count"),
                )
                .outerjoin(
                    SourceProductModel,
                    SourceProductModel.source_system_id == SourceSystemModel.id,
                )
                .group_by(SourceSystemModel.id)
                .order_by(SourceSystemModel.code.asc())
            )
        ).all()

        latest_runs = (
            await session.execute(
                select(
                    IngestionRunModel.source_system_id,
                    func.max(IngestionRunModel.finished_at).label("last_import_at"),
                )
                .where(IngestionRunModel.status == "succeeded")
                .group_by(IngestionRunModel.source_system_id)
            )
        ).all()
        last_import_by_src = {r.source_system_id: r.last_import_at for r in latest_runs}

        sources = tuple(
            IntelligenceSourceOption(
                code=r.code,
                name=r.name,
                source_type=r.source_type,
                product_count=int(r.product_count),
                last_import_at=last_import_by_src.get(r.id),
                price_tax_basis=cast(PriceTaxBasis, r.price_tax_basis),
                price_tax_basis_provenance=(
                    str(r.price_tax_basis_provenance)
                    if r.price_tax_basis_provenance is not None
                    else None
                ),
                price_tax_basis_verified_at=r.price_tax_basis_verified_at,
            )
            for r in src_rows
        )

        cat_stmt = (
            select(
                SourceCategoryModel.source_system_id,
                SourceCategoryModel.external_category_id,
                SourceCategoryModel.name,
                SourceCategoryModel.slug,
                SourceCategoryModel.parent_external_category_id,
                SourceCategoryModel.hierarchy_synced_at,
                SourceCategoryModel.is_authoritative_id,
                func.count(func.distinct(SourceProductCategoryModel.source_product_id)).label(
                    "product_count"
                ),
            )
            .join(
                SourceSystemModel,
                SourceCategoryModel.source_system_id == SourceSystemModel.id,
            )
            .outerjoin(
                SourceProductCategoryModel,
                SourceProductCategoryModel.source_category_id == SourceCategoryModel.id,
            )
            .group_by(
                SourceCategoryModel.id,
                SourceCategoryModel.source_system_id,
                SourceCategoryModel.external_category_id,
                SourceCategoryModel.name,
                SourceCategoryModel.slug,
                SourceCategoryModel.parent_external_category_id,
                SourceCategoryModel.hierarchy_synced_at,
                SourceCategoryModel.is_authoritative_id,
            )
            .order_by(
                SourceCategoryModel.name.asc(),
                SourceCategoryModel.slug.asc().nulls_last(),
                SourceCategoryModel.external_category_id.asc(),
            )
        )
        if source_code is not None:
            cat_stmt = cat_stmt.where(SourceSystemModel.code == source_code)
        cat_rows = (await session.execute(cat_stmt)).all()

        # Resolve category hierarchy strictly within each source_system_id boundary.
        inputs_by_source: dict[int, list[CategoryHierarchyInput]] = defaultdict(list)
        for r in cat_rows:
            inputs_by_source[int(r.source_system_id)].append(
                CategoryHierarchyInput(
                    external_category_id=str(r.external_category_id),
                    name=str(r.name),
                    parent_external_category_id=(
                        str(r.parent_external_category_id)
                        if r.parent_external_category_id is not None
                        else None
                    ),
                    hierarchy_synced_at=r.hierarchy_synced_at,
                )
            )
        resolved_by_source = {
            src_id: resolve_category_hierarchy(items) for src_id, items in inputs_by_source.items()
        }

        category_options = tuple(
            CategoryOption(
                external_category_id=str(r.external_category_id),
                name=str(r.name),
                slug=str(r.slug) if r.slug is not None else None,
                product_count=int(r.product_count or 0),
                is_authoritative_id=bool(r.is_authoritative_id),
                parent_external_category_id=(
                    resolved_by_source[int(r.source_system_id)][
                        str(r.external_category_id)
                    ].parent_external_category_id
                ),
                hierarchy_path=(
                    resolved_by_source[int(r.source_system_id)][
                        str(r.external_category_id)
                    ].hierarchy_path
                ),
                hierarchy_status=(
                    resolved_by_source[int(r.source_system_id)][
                        str(r.external_category_id)
                    ].hierarchy_status
                ),
                depth=(
                    resolved_by_source[int(r.source_system_id)][str(r.external_category_id)].depth
                ),
            )
            for r in cat_rows
        )
        categories = tuple(dict.fromkeys(opt.name for opt in category_options))
        return sources, categories, category_options

    async def load_source_system(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
    ) -> SourceSystemInfo:
        session = require_sqlalchemy_context(ctx).session
        src = await session.scalar(
            select(SourceSystemModel).where(SourceSystemModel.code == source_code)
        )
        if src is None:
            raise GscNotFoundError(f"Source system '{source_code}' was not found.")
        return SourceSystemInfo(
            id=src.id,
            code=src.code,
            name=src.name,
            source_type=src.source_type,
        )

    async def list_filtered_source_products(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_system_id: int,
        source_code: str,
        q: str | None,
        category: str | None,
        external_category_id: str | None,
        status: str | None,
        stock_status: str | None,
    ) -> tuple[ExplorerCatalogProduct, ...]:
        session = require_sqlalchemy_context(ctx).session
        stmt = (
            select(
                SourceProductModel.id.label("sp_id"),
                SourceProductModel.canonical_product_id,
                CanonicalProductModel.title.label("canonical_title"),
                CanonicalProductModel.canonical_slug,
                SourceProductModel.external_id,
                SourceProductModel.sku,
                SourceProductModel.category_name,
                SourceProductModel.status,
                SourceProductModel.stock_status,
                SourceProductModel.stock_quantity,
                SourceProductModel.price_amount,
                SourceProductModel.currency,
                SourceProductModel.permalink,
                SourceProductModel.last_seen_at,
                SourceProductModel.source_modified_at,
                SourceProductModel.primary_image_url,
                SourceProductModel.primary_thumbnail_url,
                SourceProductModel.primary_image_alt,
                SourceProductModel.primary_image_external_id,
            )
            .join(
                CanonicalProductModel,
                SourceProductModel.canonical_product_id == CanonicalProductModel.id,
            )
            .where(SourceProductModel.source_system_id == source_system_id)
        )
        if q and q.strip():
            term = f"%{q.strip()}%"
            stmt = stmt.where(
                or_(
                    SourceProductModel.sku.ilike(term),
                    SourceProductModel.title.ilike(term),
                    CanonicalProductModel.title.ilike(term),
                    SourceProductModel.external_id.ilike(term),
                )
            )
        if (external_category_id and external_category_id.strip()) or (
            category and category.strip()
        ):
            resolved_cat = await self._resolve_source_category(
                session,
                source_system_id=source_system_id,
                source_code=source_code,
                external_category_id=external_category_id,
                category_name=category,
                allow_missing_name=True,
            )
            if resolved_cat is None:
                stmt = stmt.where(literal(False))
            else:
                stmt = stmt.where(
                    exists(
                        select(1).where(
                            SourceProductCategoryModel.source_product_id == SourceProductModel.id,
                            SourceProductCategoryModel.source_category_id == resolved_cat.id,
                        )
                    )
                )
        if status and status.strip():
            stmt = stmt.where(SourceProductModel.status == status.strip())
        if stock_status and stock_status.strip():
            stmt = stmt.where(SourceProductModel.stock_status == stock_status.strip())

        sp_rows = (await session.execute(stmt)).all()
        return tuple(
            ExplorerCatalogProduct(
                sp_id=int(r.sp_id),
                canonical_product_id=int(r.canonical_product_id),
                canonical_title=str(r.canonical_title),
                canonical_slug=str(r.canonical_slug),
                external_id=str(r.external_id),
                sku=str(r.sku) if r.sku is not None else None,
                category_name=str(r.category_name) if r.category_name is not None else None,
                status=str(r.status),
                stock_status=str(r.stock_status),
                stock_quantity=(int(r.stock_quantity) if r.stock_quantity is not None else None),
                price_amount=(Decimal(str(r.price_amount)) if r.price_amount is not None else None),
                currency=str(r.currency),
                permalink=str(r.permalink) if r.permalink is not None else None,
                last_seen_at=r.last_seen_at,
                source_modified_at=r.source_modified_at,
                primary_image_url=(
                    str(r.primary_image_url) if r.primary_image_url is not None else None
                ),
                primary_thumbnail_url=(
                    str(r.primary_thumbnail_url) if r.primary_thumbnail_url is not None else None
                ),
                primary_image_alt=(
                    str(r.primary_image_alt) if r.primary_image_alt is not None else None
                ),
                primary_image_external_id=(
                    str(r.primary_image_external_id)
                    if r.primary_image_external_id is not None
                    else None
                ),
            )
            for r in sp_rows
        )

    async def load_canonical_member_counts(
        self,
        ctx: AnalyticalReadContext,
        *,
        canonical_ids: Sequence[int],
    ) -> dict[int, int]:
        if not canonical_ids:
            return {}
        session = require_sqlalchemy_context(ctx).session
        cnt_rows = (
            await session.execute(
                select(
                    SourceProductModel.canonical_product_id,
                    func.count(SourceProductModel.id).label("cnt"),
                )
                .where(SourceProductModel.canonical_product_id.in_(list(canonical_ids)))
                .group_by(SourceProductModel.canonical_product_id)
            )
        ).all()
        return {int(r.canonical_product_id): int(r.cnt) for r in cnt_rows}

    async def get_product_detail(
        self,
        ctx: AnalyticalReadContext,
        *,
        canonical_product_id: int,
        source_code: str,
    ) -> UnifiedProductDetail:
        session = require_sqlalchemy_context(ctx).session
        canonical = await session.scalar(
            select(CanonicalProductModel).where(CanonicalProductModel.id == canonical_product_id)
        )
        if canonical is None:
            raise GscNotFoundError(f"Canonical product #{canonical_product_id} was not found.")

        member_rows = (
            await session.execute(
                select(SourceProductModel, SourceSystemModel)
                .join(
                    SourceSystemModel,
                    SourceProductModel.source_system_id == SourceSystemModel.id,
                )
                .where(SourceProductModel.canonical_product_id == canonical_product_id)
                .order_by(SourceSystemModel.code.asc(), SourceProductModel.id.asc())
            )
        ).all()
        if not member_rows:
            raise GscNotFoundError(
                f"Canonical product #{canonical_product_id} has no source products."
            )

        members = tuple(
            SourceProductCommercialMember(
                source_product_id=sp.id,
                source_code=ss.code,
                source_name=ss.name,
                external_id=sp.external_id,
                sku=sp.sku,
                title=sp.title,
                category_name=sp.category_name,
                status=sp.status,
                stock_status=sp.stock_status,
                stock_quantity=sp.stock_quantity,
                price_amount=sp.price_amount,
                regular_price_amount=sp.regular_price_amount,
                sale_price_amount=sp.sale_price_amount,
                currency=sp.currency,
                language_code=sp.language_code,
                permalink=sp.permalink,
                is_active=sp.is_active,
                last_seen_at=sp.last_seen_at,
                source_modified_at=sp.source_modified_at,
                primary_image_url=sp.primary_image_url,
                primary_thumbnail_url=sp.primary_thumbnail_url,
                primary_image_alt=sp.primary_image_alt,
                primary_image_external_id=sp.primary_image_external_id,
                price_tax_basis=cast(PriceTaxBasis, ss.price_tax_basis),
                price_tax_basis_provenance=ss.price_tax_basis_provenance,
                price_tax_basis_verified_at=ss.price_tax_basis_verified_at,
            )
            for sp, ss in member_rows
        )

        selected_matches = [m for m in members if m.source_code == source_code]
        if not selected_matches:
            raise GscNotFoundError(
                f"Canonical product #{canonical_product_id} has no member "
                f"in source '{source_code}'."
            )
        selected_member = selected_matches[0]

        selected_src_id = next(ss.id for _, ss in member_rows if ss.code == source_code)
        last_import_at = await session.scalar(
            select(func.max(IngestionRunModel.finished_at)).where(
                IngestionRunModel.source_system_id == selected_src_id,
                IngestionRunModel.status == "succeeded",
            )
        )

        selected_sp_ids = [m.source_product_id for m in selected_matches]
        alias_models = (
            await session.scalars(
                select(SourceProductUrlAliasModel)
                .where(SourceProductUrlAliasModel.source_product_id.in_(selected_sp_ids))
                .order_by(
                    SourceProductUrlAliasModel.language_code.asc(),
                    SourceProductUrlAliasModel.normalized_path.asc(),
                )
            )
        ).all()

        src_host_map: dict[str, set[str]] = {
            ss.code: (_collect_hosts(ss.canonical_hosts) | _collect_hosts(ss.local_hosts))
            for _, ss in member_rows
        }
        gsc_prop_rows = (await session.scalars(select(GscPropertyModel))).all()
        for prop in gsc_prop_rows:
            for code in prop.eligible_source_codes:
                if code in src_host_map:
                    src_host_map[code].update(_collect_hosts(prop.canonical_hosts))
                    src_host_map[code].update(_collect_hosts(prop.snapshot_hosts))

        localized_urls: list[LocalizedProductUrl] = []
        for m in selected_matches:
            allowed_hosts = frozenset(src_host_map.get(m.source_code, set()))
            if m.permalink and allowed_hosts:
                norm = normalize_url_for_store(m.permalink, allowed_hosts=allowed_hosts)
                if norm.host_allowed:
                    localized_urls.append(
                        LocalizedProductUrl(
                            source_product_id=m.source_product_id,
                            language_code=m.language_code or "es",
                            normalized_path=norm.normalized_path,
                            reference_url=m.permalink,
                            match_kind="direct_permalink",
                            verification_method="source_products.permalink",
                            provenance=f"{m.source_code}#{m.external_id}",
                            is_active=m.is_active,
                        )
                    )
        for a in alias_models:
            localized_urls.append(
                LocalizedProductUrl(
                    source_product_id=a.source_product_id,
                    language_code=a.language_code,
                    normalized_path=a.normalized_path,
                    reference_url=a.reference_url,
                    match_kind=cast(GscAliasType, a.alias_type),
                    verification_method=a.verification_method or "wpml_trid_db_snapshot",
                    provenance=a.provenance,
                    is_active=a.is_active,
                )
            )

        selected_sp_row = next(sp for sp, ss in member_rows if ss.code == source_code)
        category_options = await self._load_product_categories(
            session,
            source_product_id=selected_sp_row.id,
            source_system_id=selected_src_id,
        )
        categories = tuple(opt.name for opt in category_options)

        return UnifiedProductDetail(
            canonical_product_id=canonical.id,
            canonical_title=canonical.title,
            canonical_slug=canonical.canonical_slug,
            selected_source_code=source_code,
            selected_member=selected_member,
            confirmed_members=members,
            localized_urls=tuple(localized_urls),
            catalog_last_import_at=last_import_at,
            catalog_freshness_note=(
                "Commercial price, stock, and status reflect the latest imported snapshot, "
                "not live storefront state. WPML translations share the same physical stock."
            ),
            categories=categories,
            category_options=category_options,
        )

    async def resolve_product_performance_scope(
        self,
        ctx: AnalyticalReadContext,
        *,
        canonical_product_id: int,
        source_code: str,
        source_product_id: int | None,
    ) -> ProductPerformanceScope:
        session = require_sqlalchemy_context(ctx).session
        sp_rows = (
            await session.execute(
                select(SourceProductModel, SourceSystemModel)
                .join(
                    SourceSystemModel,
                    SourceProductModel.source_system_id == SourceSystemModel.id,
                )
                .where(
                    SourceProductModel.canonical_product_id == canonical_product_id,
                    SourceSystemModel.code == source_code,
                )
            )
        ).all()
        if not sp_rows:
            raise GscNotFoundError(
                f"Canonical product #{canonical_product_id} has no member "
                f"in source '{source_code}'."
            )

        if source_product_id is not None:
            target_sp_ids = {sp.id for sp, _ in sp_rows if sp.id == source_product_id}
            if not target_sp_ids:
                raise GscNotFoundError(
                    f"Source product #{source_product_id} is not in canonical "
                    f"#{canonical_product_id} for source '{source_code}'."
                )
            scope_kind: ProductScopeKind = "source_product"
        else:
            target_sp_ids = {sp.id for sp, _ in sp_rows}
            scope_kind = "source_product" if len(target_sp_ids) == 1 else "canonical_group"

        return ProductPerformanceScope(
            source_system_id=sp_rows[0][0].source_system_id,
            scope_kind=scope_kind,
            target_sp_ids=target_sp_ids,
            catalog_currency=sp_rows[0][0].currency,
        )

    async def resolve_comparison_targets(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        targets: tuple[ComparisonProductTarget, ...],
    ) -> tuple[SourceSystemInfo, tuple[ResolvedComparisonTarget, ...]]:
        session = require_sqlalchemy_context(ctx).session
        src_sys = await session.scalar(
            select(SourceSystemModel).where(SourceSystemModel.code == source_code)
        )
        if src_sys is None:
            raise GscNotFoundError(f"Source '{source_code}' was not found.")

        canonical_ids = list({t.canonical_product_id for t in targets})
        sp_rows = (
            await session.execute(
                select(SourceProductModel, CanonicalProductModel)
                .join(
                    CanonicalProductModel,
                    SourceProductModel.canonical_product_id == CanonicalProductModel.id,
                )
                .where(
                    SourceProductModel.source_system_id == src_sys.id,
                    SourceProductModel.canonical_product_id.in_(canonical_ids),
                )
                .order_by(SourceProductModel.is_active.desc(), SourceProductModel.id.asc())
            )
        ).all()

        by_canonical: dict[int, list[tuple[SourceProductModel, CanonicalProductModel]]] = (
            defaultdict(list)
        )
        for sp, canon in sp_rows:
            by_canonical[canon.id].append((sp, canon))

        all_sp_ids: set[int] = set()
        raw_resolved: list[
            tuple[
                int,
                ComparisonProductTarget,
                list[SourceProductModel],
                CanonicalProductModel,
                ProductScopeKind,
                SourceProductModel,
                set[int],
            ]
        ] = []
        for idx, req_target in enumerate(targets):
            c_rows = by_canonical.get(req_target.canonical_product_id)
            if not c_rows:
                raise GscNotFoundError(
                    f"Canonical product #{req_target.canonical_product_id} has no member in "
                    f"source '{source_code}'."
                )
            members = [sp for sp, _ in c_rows]
            canon_model = c_rows[0][1]
            if req_target.source_product_id is not None:
                matched = [sp for sp in members if sp.id == req_target.source_product_id]
                if not matched:
                    raise GscNotFoundError(
                        f"Source product #{req_target.source_product_id} is not in canonical "
                        f"#{req_target.canonical_product_id} for source '{source_code}'."
                    )
                rep = matched[0]
                sp_ids = {rep.id}
                scope_kind: ProductScopeKind = "source_product"
            else:
                rep = members[0]
                sp_ids = {sp.id for sp in members}
                scope_kind = "source_product" if len(sp_ids) == 1 else "canonical_group"
            all_sp_ids.update(sp_ids)
            raw_resolved.append((idx, req_target, members, canon_model, scope_kind, rep, sp_ids))

        alias_rows = (
            await session.execute(
                select(
                    SourceProductUrlAliasModel.source_product_id,
                    SourceProductUrlAliasModel.language_code,
                    SourceProductUrlAliasModel.alias_type,
                ).where(
                    SourceProductUrlAliasModel.source_system_id == src_sys.id,
                    SourceProductUrlAliasModel.source_product_id.in_(list(all_sp_ids)),
                    SourceProductUrlAliasModel.is_active.is_(True),
                )
            )
        ).all()
        aliases_by_sp: dict[int, list[tuple[str, str]]] = defaultdict(list)
        for sp_id, lang, a_type in alias_rows:
            aliases_by_sp[int(sp_id)].append((str(lang), str(a_type)))

        resolved_list: list[ResolvedComparisonTarget] = []
        for idx, req_t, members, canon_model, scope_kind, rep, sp_ids in raw_resolved:
            active_members = [m for m in members if m.id in sp_ids]
            member_aliases = [
                alias for m in active_members for alias in aliases_by_sp.get(m.id, [])
            ]
            url_count, genuine_langs, fallback_only = summarize_wpml_language_coverage(
                has_permalink_flags=[bool(m.permalink) for m in active_members],
                member_languages=[m.language_code for m in active_members],
                aliases=member_aliases,
            )
            resolved_list.append(
                ResolvedComparisonTarget(
                    target_idx=idx,
                    canonical_product_id=canon_model.id,
                    canonical_title=canon_model.title,
                    canonical_slug=canon_model.canonical_slug,
                    confirmed_member_count=len(members),
                    source_code=src_sys.code,
                    source_name=src_sys.name,
                    source_product_id=req_t.source_product_id,
                    representative_sp_id=rep.id,
                    scope_kind=scope_kind,
                    target_sp_ids=frozenset(sp_ids),
                    external_id=rep.external_id,
                    sku=rep.sku,
                    category_name=rep.category_name,
                    status=rep.status,
                    stock_status=rep.stock_status,
                    stock_quantity=rep.stock_quantity,
                    price_amount=rep.price_amount,
                    regular_price_amount=rep.regular_price_amount,
                    sale_price_amount=rep.sale_price_amount,
                    currency=rep.currency,
                    permalink=rep.permalink,
                    source_modified_at=rep.source_modified_at,
                    last_seen_at=rep.last_seen_at,
                    localized_url_count=url_count,
                    genuine_translation_languages=genuine_langs,
                    fallback_only_languages=fallback_only,
                    primary_image_url=rep.primary_image_url,
                    primary_thumbnail_url=rep.primary_thumbnail_url,
                    primary_image_alt=rep.primary_image_alt,
                    primary_image_external_id=rep.primary_image_external_id,
                )
            )

        return (
            SourceSystemInfo(
                id=src_sys.id,
                code=src_sys.code,
                name=src_sys.name,
                source_type=src_sys.source_type,
            ),
            tuple(resolved_list),
        )

    async def load_cohort_context_and_peers(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_system_id: int,
        source_code: str,
        target_canonical_product_id: int,
        target_sp_id: int,
        cohort_type: CohortKind,
        cohort_targets: tuple[ComparisonProductTarget, ...],
        filters: CohortFilterCriteria,
        exclude_target: bool,
    ) -> CohortResolvedContext:
        session = require_sqlalchemy_context(ctx).session

        target_cat_options = await self._load_product_categories(
            session,
            source_product_id=target_sp_id,
            source_system_id=source_system_id,
        )
        target_available_categories = tuple(opt.name for opt in target_cat_options)

        resolved_cat: SourceCategoryModel | None = None
        if cohort_type == "same_category":
            if len(target_cat_options) == 0:
                raise GscValidationError(
                    "Target product has no assigned WooCommerce category for "
                    "same-category cohort comparison."
                )
            if filters.external_category_id is None and filters.category_name is None:
                if len(target_cat_options) > 1:
                    cats_txt = ", ".join(
                        f"{o.name} (id={o.external_category_id}"
                        + (f", slug={o.slug}" if o.slug else "")
                        + ")"
                        for o in target_cat_options
                    )
                    raise GscValidationError(
                        f"Target product belongs to multiple categories ({cats_txt}); "
                        "specify filters.external_category_id explicitly."
                    )
                target_only = target_cat_options[0]
                resolved_cat = await self._resolve_source_category(
                    session,
                    source_system_id=source_system_id,
                    source_code=source_code,
                    external_category_id=target_only.external_category_id,
                    category_name=None,
                    allow_missing_name=False,
                )
            else:
                resolved_cat = await self._resolve_source_category(
                    session,
                    source_system_id=source_system_id,
                    source_code=source_code,
                    external_category_id=filters.external_category_id,
                    category_name=filters.category_name,
                    allow_missing_name=False,
                )
                assert resolved_cat is not None
                if resolved_cat.external_category_id not in {
                    o.external_category_id for o in target_cat_options
                }:
                    cats_txt = ", ".join(
                        f"{o.name} (id={o.external_category_id})" for o in target_cat_options
                    )
                    raise GscValidationError(
                        f"Selected category '{resolved_cat.name}' "
                        f"(id={resolved_cat.external_category_id}) "
                        f"is not assigned to the target product ({cats_txt})."
                    )
        elif (filters.external_category_id and filters.external_category_id.strip()) or (
            filters.category_name and filters.category_name.strip()
        ):
            resolved_cat = await self._resolve_source_category(
                session,
                source_system_id=source_system_id,
                source_code=source_code,
                external_category_id=filters.external_category_id,
                category_name=filters.category_name,
                allow_missing_name=False,
            )

        selected_category: str | None = resolved_cat.name if resolved_cat is not None else None

        cols = [
            SourceProductModel.id.label("sp_id"),
            SourceProductModel.canonical_product_id,
            SourceProductModel.price_amount,
            SourceProductModel.currency,
            SourceProductModel.stock_status,
            SourceProductModel.stock_quantity,
            SourceProductModel.status,
            SourceProductModel.product_type,
            SourceProductModel.category_name,
            SourceProductModel.is_active,
        ]
        cohort_stmt = select(*cols).where(
            SourceProductModel.source_system_id == source_system_id,
            SourceProductModel.canonical_product_id.is_not(None),
        )
        if resolved_cat is not None:
            cohort_stmt = cohort_stmt.join(
                SourceProductCategoryModel,
                SourceProductCategoryModel.source_product_id == SourceProductModel.id,
            ).where(SourceProductCategoryModel.source_category_id == resolved_cat.id)

        if cohort_type == "explicit_products":
            explicit_cids = list({ct.canonical_product_id for ct in cohort_targets})
            cohort_stmt = cohort_stmt.where(
                SourceProductModel.canonical_product_id.in_(explicit_cids)
            )
        else:
            if filters.is_active is not None:
                cohort_stmt = cohort_stmt.where(SourceProductModel.is_active.is_(filters.is_active))
            if filters.status:
                cohort_stmt = cohort_stmt.where(SourceProductModel.status == filters.status)
            if filters.stock_status:
                cohort_stmt = cohort_stmt.where(
                    SourceProductModel.stock_status == filters.stock_status
                )
            if filters.product_type:
                cohort_stmt = cohort_stmt.where(
                    SourceProductModel.product_type == filters.product_type
                )
            if filters.min_price is not None:
                cohort_stmt = cohort_stmt.where(
                    SourceProductModel.price_amount >= filters.min_price
                )
            if filters.max_price is not None:
                cohort_stmt = cohort_stmt.where(
                    SourceProductModel.price_amount <= filters.max_price
                )
            if filters.search and filters.search.strip():
                term = f"%{filters.search.strip()}%"
                cohort_stmt = cohort_stmt.where(
                    or_(
                        SourceProductModel.title.ilike(term),
                        SourceProductModel.sku.ilike(term),
                        SourceProductModel.external_id.ilike(term),
                    )
                )

        cohort_stmt = cohort_stmt.order_by(
            SourceProductModel.is_active.desc(), SourceProductModel.id.asc()
        )
        raw_cohort_rows = (await session.execute(cohort_stmt)).all()

        explicit_sp_by_canon: dict[int, set[int]] = defaultdict(set)
        if cohort_type == "explicit_products":
            loaded_cids = {int(r.canonical_product_id) for r in raw_cohort_rows}
            loaded_sp_ids = {int(r.sp_id) for r in raw_cohort_rows}
            for ct in cohort_targets:
                if ct.canonical_product_id not in loaded_cids:
                    raise GscNotFoundError(
                        f"Cohort product canonical #{ct.canonical_product_id} has no member "
                        f"in source '{source_code}'."
                    )
                if ct.source_product_id is not None:
                    if ct.source_product_id not in loaded_sp_ids:
                        raise GscNotFoundError(
                            f"Cohort source_product #{ct.source_product_id} was not found "
                            f"for canonical #{ct.canonical_product_id} in '{source_code}'."
                        )
                    explicit_sp_by_canon[ct.canonical_product_id].add(ct.source_product_id)

        by_canon_rows: dict[int, list[Row[Any]]] = defaultdict(list)
        for row in raw_cohort_rows:
            cid = int(row.canonical_product_id)
            if cid in explicit_sp_by_canon and int(row.sp_id) not in explicit_sp_by_canon[cid]:
                continue
            by_canon_rows[cid].append(row)

        eligible_before_exclusion = len(by_canon_rows)
        target_excluded = False
        if exclude_target and target_canonical_product_id in by_canon_rows:
            by_canon_rows.pop(target_canonical_product_id)
            target_excluded = True

        dedup_removed = sum(max(0, len(rows) - 1) for rows in by_canon_rows.values())

        peers = tuple(
            CohortPeerInput(
                canonical_product_id=cid,
                currency=str(c_rows[0].currency),
                stock_status=str(c_rows[0].stock_status),
                price_amount=(
                    Decimal(str(c_rows[0].price_amount))
                    if c_rows[0].price_amount is not None
                    else None
                ),
                stock_quantity=(
                    int(c_rows[0].stock_quantity) if c_rows[0].stock_quantity is not None else None
                ),
                source_product_ids=frozenset(int(r.sp_id) for r in c_rows),
            )
            for cid, c_rows in by_canon_rows.items()
        )
        return CohortResolvedContext(
            selected_category=selected_category,
            selected_external_category_id=(
                resolved_cat.external_category_id if resolved_cat is not None else None
            ),
            selected_category_slug=(resolved_cat.slug if resolved_cat is not None else None),
            selected_category_is_authoritative_id=(
                resolved_cat.is_authoritative_id if resolved_cat is not None else None
            ),
            target_available_categories=target_available_categories,
            target_available_category_options=target_cat_options,
            eligible_before_exclusion=eligible_before_exclusion,
            target_excluded=target_excluded,
            deduplicated_members_removed=dedup_removed,
            peers=peers,
        )

    async def load_source_freshness_meta(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_system_id: int,
        default_currency: str,
    ) -> SourceFreshnessInput:
        session = require_sqlalchemy_context(ctx).session
        latest_ing = await session.scalar(
            select(IngestionRunModel)
            .where(
                IngestionRunModel.source_system_id == source_system_id,
                IngestionRunModel.status == "succeeded",
            )
            .order_by(IngestionRunModel.started_at.desc(), IngestionRunModel.id.desc())
            .limit(1)
        )
        max_modified = await session.scalar(
            select(func.max(SourceProductModel.source_modified_at)).where(
                SourceProductModel.source_system_id == source_system_id
            )
        )
        latest_loc = await session.scalar(
            select(LocalizationSyncRunModel)
            .where(
                LocalizationSyncRunModel.source_system_id == source_system_id,
                LocalizationSyncRunModel.status == "succeeded",
            )
            .order_by(
                LocalizationSyncRunModel.started_at.desc(),
                LocalizationSyncRunModel.id.desc(),
            )
            .limit(1)
        )
        run_mode: str | None = None
        complete_scan: bool | None = None
        if latest_ing is not None:
            fx = latest_ing.fixture_name
            if fx.startswith("woocommerce:complete:"):
                run_mode = "complete"
                complete_scan = True
            elif fx.startswith("woocommerce:sample:"):
                run_mode = "sample"
                complete_scan = False
            else:
                run_mode = "fixture"
                complete_scan = True

        return SourceFreshnessInput(
            catalog_last_import_at=(
                (latest_ing.finished_at or latest_ing.started_at) if latest_ing else None
            ),
            catalog_latest_source_modified_at=max_modified,
            catalog_last_run_mode=run_mode,
            catalog_complete_scan=complete_scan,
            catalog_currency=default_currency,
            localization_snapshot_id=latest_loc.snapshot_id if latest_loc else None,
            localization_snapshot_mode=latest_loc.snapshot_mode if latest_loc else None,
            localization_last_sync_at=(
                (latest_loc.finished_at or latest_loc.started_at) if latest_loc else None
            ),
            localization_primary_validated=(latest_loc.primary_validated if latest_loc else None),
        )

    async def _load_product_categories(
        self,
        session: AsyncSession,
        *,
        source_product_id: int,
        source_system_id: int,
    ) -> tuple[CategoryOption, ...]:
        rows = (
            await session.execute(
                select(
                    SourceCategoryModel.external_category_id,
                    SourceCategoryModel.name,
                    SourceCategoryModel.slug,
                    SourceCategoryModel.is_authoritative_id,
                )
                .join(
                    SourceProductCategoryModel,
                    SourceProductCategoryModel.source_category_id == SourceCategoryModel.id,
                )
                .where(
                    SourceProductCategoryModel.source_product_id == source_product_id,
                    SourceCategoryModel.source_system_id == source_system_id,
                )
                .order_by(SourceProductCategoryModel.position.asc(), SourceCategoryModel.id.asc())
            )
        ).all()
        if not rows:
            return ()
        all_source_cat_rows = (
            await session.execute(
                select(
                    SourceCategoryModel.external_category_id,
                    SourceCategoryModel.name,
                    SourceCategoryModel.parent_external_category_id,
                    SourceCategoryModel.hierarchy_synced_at,
                ).where(SourceCategoryModel.source_system_id == source_system_id)
            )
        ).all()
        resolved = resolve_category_hierarchy(
            [
                CategoryHierarchyInput(
                    external_category_id=str(c.external_category_id),
                    name=str(c.name),
                    parent_external_category_id=(
                        str(c.parent_external_category_id)
                        if c.parent_external_category_id is not None
                        else None
                    ),
                    hierarchy_synced_at=c.hierarchy_synced_at,
                )
                for c in all_source_cat_rows
            ]
        )
        return tuple(
            CategoryOption(
                external_category_id=str(r.external_category_id),
                name=str(r.name),
                slug=str(r.slug) if r.slug is not None else None,
                is_authoritative_id=bool(r.is_authoritative_id),
                parent_external_category_id=(
                    resolved[str(r.external_category_id)].parent_external_category_id
                    if str(r.external_category_id) in resolved
                    else None
                ),
                hierarchy_path=(
                    resolved[str(r.external_category_id)].hierarchy_path
                    if str(r.external_category_id) in resolved
                    else None
                ),
                hierarchy_status=(
                    resolved[str(r.external_category_id)].hierarchy_status
                    if str(r.external_category_id) in resolved
                    else "unknown"
                ),
                depth=(
                    resolved[str(r.external_category_id)].depth
                    if str(r.external_category_id) in resolved
                    else None
                ),
            )
            for r in rows
        )

    async def _resolve_source_category(
        self,
        session: AsyncSession,
        *,
        source_system_id: int,
        source_code: str,
        external_category_id: str | None,
        category_name: str | None,
        allow_missing_name: bool,
    ) -> SourceCategoryModel | None:
        ext_id = external_category_id.strip() if external_category_id else None
        name = category_name.strip() if category_name else None
        if ext_id:
            row = await session.scalar(
                select(SourceCategoryModel).where(
                    SourceCategoryModel.source_system_id == source_system_id,
                    SourceCategoryModel.external_category_id == ext_id,
                )
            )
            if row is None:
                raise GscValidationError(
                    f"Unknown external_category_id '{ext_id}' in source '{source_code}'."
                )
            if name and row.name != name:
                raise GscValidationError(
                    f"Category mismatch in '{source_code}': external_category_id '{ext_id}' "
                    f"belongs to '{row.name}', not '{name}'."
                )
            return row
        if name:
            matches = (
                await session.scalars(
                    select(SourceCategoryModel)
                    .where(
                        SourceCategoryModel.source_system_id == source_system_id,
                        SourceCategoryModel.name == name,
                    )
                    .order_by(SourceCategoryModel.external_category_id.asc())
                )
            ).all()
            if len(matches) == 0:
                if allow_missing_name:
                    return None
                raise GscValidationError(
                    f"Category '{name}' was not found in source '{source_code}'."
                )
            if len(matches) > 1:
                options_txt = ", ".join(
                    f"id={m.external_category_id}" + (f" ({m.slug})" if m.slug else "")
                    for m in matches
                )
                raise GscValidationError(
                    f"Category name '{name}' is ambiguous across {len(matches)} categories "
                    f"in '{source_code}' ({options_txt}); specify external_category_id explicitly."
                )
            return matches[0]
        return None
