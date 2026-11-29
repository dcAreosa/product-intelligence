"""Shared SQLAlchemy catalog candidate and URL-alias queries for source attribution."""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from product_intelligence.domain.ads import AdsCatalogCandidate
from product_intelligence.domain.analytics import CatalogAttributionCandidate
from product_intelligence.domain.gsc import (
    GscAliasType,
    GscCatalogCandidate,
    GscUrlAliasRecord,
)
from product_intelligence.domain.products import ProductType, normalize_sku_with_policy
from product_intelligence.infrastructure.db.models import (
    CanonicalProductModel,
    SourceProductIdentifierHistoryModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)


async def load_gsc_catalog_candidates(
    session: AsyncSession,
    eligible_source_codes: Sequence[str],
) -> tuple[GscCatalogCandidate, ...]:
    """Load eligible catalog products used to attribute GSC page URLs."""
    if not eligible_source_codes:
        return ()
    rows = (
        await session.execute(
            select(
                SourceProductModel.id,
                SourceProductModel.canonical_product_id,
                CanonicalProductModel.title.label("canonical_title"),
                SourceSystemModel.code.label("source_code"),
                SourceProductModel.external_id,
                SourceProductModel.sku,
                SourceProductModel.permalink,
                SourceProductModel.language_code,
                SourceProductModel.is_active,
            )
            .join(
                SourceSystemModel,
                SourceProductModel.source_system_id == SourceSystemModel.id,
            )
            .join(
                CanonicalProductModel,
                SourceProductModel.canonical_product_id == CanonicalProductModel.id,
            )
            .where(SourceSystemModel.code.in_(list(eligible_source_codes)))
        )
    ).all()
    return tuple(
        GscCatalogCandidate(
            source_product_id=r.id,
            canonical_product_id=r.canonical_product_id,
            canonical_title=r.canonical_title,
            source_code=r.source_code,
            external_id=r.external_id,
            sku=r.sku,
            permalink=r.permalink,
            language_code=r.language_code,
            is_active=r.is_active,
        )
        for r in rows
    )


async def load_gsc_url_aliases(
    session: AsyncSession,
    eligible_source_codes: Sequence[str],
) -> tuple[GscUrlAliasRecord, ...]:
    """Load active localized URL aliases (including WPML fallbacks) for eligible sources."""
    if not eligible_source_codes:
        return ()
    rows = (
        await session.execute(
            select(
                SourceProductUrlAliasModel.source_product_id,
                SourceProductModel.canonical_product_id,
                CanonicalProductModel.title.label("canonical_title"),
                SourceSystemModel.code.label("source_code"),
                SourceProductModel.external_id,
                SourceProductModel.sku,
                SourceProductUrlAliasModel.normalized_path,
                SourceProductUrlAliasModel.reference_url,
                SourceProductUrlAliasModel.language_code,
                SourceProductUrlAliasModel.alias_type,
                SourceProductUrlAliasModel.provenance,
            )
            .join(
                SourceSystemModel,
                SourceProductUrlAliasModel.source_system_id == SourceSystemModel.id,
            )
            .join(
                SourceProductModel,
                SourceProductUrlAliasModel.source_product_id == SourceProductModel.id,
            )
            .join(
                CanonicalProductModel,
                SourceProductModel.canonical_product_id == CanonicalProductModel.id,
            )
            .where(
                SourceSystemModel.code.in_(list(eligible_source_codes)),
                SourceProductUrlAliasModel.is_active.is_(True),
            )
        )
    ).all()
    return tuple(
        GscUrlAliasRecord(
            source_product_id=r.source_product_id,
            canonical_product_id=r.canonical_product_id,
            canonical_title=r.canonical_title,
            source_code=r.source_code,
            external_id=r.external_id,
            sku=r.sku,
            normalized_path=r.normalized_path,
            reference_url=r.reference_url,
            language_code=r.language_code,
            alias_type=cast(GscAliasType, r.alias_type),
            provenance=r.provenance,
        )
        for r in rows
    )


async def load_ga4_catalog_candidates(
    session: AsyncSession,
    source_codes: Sequence[str],
) -> list[CatalogAttributionCandidate]:
    """Load current and historical catalog attribution candidates for GA4 resolution."""
    if not source_codes:
        return []
    rows = (
        await session.execute(
            select(
                SourceProductModel.id,
                SourceProductModel.canonical_product_id,
                CanonicalProductModel.title.label("canonical_title"),
                SourceSystemModel.code.label("source_code"),
                SourceProductModel.external_id,
                SourceProductModel.sku,
                SourceProductModel.product_type,
                SourceProductModel.variant_attributes,
                SourceProductModel.title,
                SourceProductModel.is_active,
            )
            .join(
                SourceSystemModel,
                SourceProductModel.source_system_id == SourceSystemModel.id,
            )
            .join(
                CanonicalProductModel,
                SourceProductModel.canonical_product_id == CanonicalProductModel.id,
            )
            .where(SourceSystemModel.code.in_(list(source_codes)))
            .order_by(SourceProductModel.id.asc())
        )
    ).all()
    candidates: list[CatalogAttributionCandidate] = []
    seen_sp_skus: set[tuple[int, str]] = set()
    for r in rows:
        cleaned_sku = normalize_sku_with_policy(r.sku, "exact_trimmed")
        if cleaned_sku is not None:
            seen_sp_skus.add((int(r.id), cleaned_sku))
        candidates.append(
            CatalogAttributionCandidate(
                source_product_id=r.id,
                canonical_product_id=r.canonical_product_id,
                canonical_title=r.canonical_title,
                source_code=r.source_code,
                external_id=r.external_id,
                sku=cleaned_sku if cleaned_sku is not None else r.sku,
                product_type=cast(ProductType, r.product_type),
                variant_attributes=r.variant_attributes,
                title=r.title,
                is_active=r.is_active,
            )
        )

    hist_rows = (
        await session.execute(
            select(
                SourceProductIdentifierHistoryModel.source_product_id,
                SourceProductModel.canonical_product_id,
                CanonicalProductModel.title.label("canonical_title"),
                SourceSystemModel.code.label("source_code"),
                SourceProductModel.external_id,
                SourceProductIdentifierHistoryModel.sku,
                SourceProductModel.product_type,
                SourceProductModel.variant_attributes,
                SourceProductModel.title,
            )
            .join(
                SourceProductModel,
                SourceProductIdentifierHistoryModel.source_product_id == SourceProductModel.id,
            )
            .join(
                SourceSystemModel,
                SourceProductIdentifierHistoryModel.source_system_id == SourceSystemModel.id,
            )
            .join(
                CanonicalProductModel,
                SourceProductModel.canonical_product_id == CanonicalProductModel.id,
            )
            .where(
                SourceSystemModel.code.in_(list(source_codes)),
                SourceProductIdentifierHistoryModel.sku.is_not(None),
                SourceProductIdentifierHistoryModel.sku != "",
            )
            .order_by(SourceProductIdentifierHistoryModel.id.asc())
        )
    ).all()
    for hr in hist_rows:
        hist_sku = normalize_sku_with_policy(hr.sku, "exact_trimmed")
        if hist_sku is None:
            continue
        key = (int(hr.source_product_id), hist_sku)
        if key in seen_sp_skus:
            continue
        seen_sp_skus.add(key)
        candidates.append(
            CatalogAttributionCandidate(
                source_product_id=hr.source_product_id,
                canonical_product_id=hr.canonical_product_id,
                canonical_title=hr.canonical_title,
                source_code=hr.source_code,
                external_id=hr.external_id,
                sku=hist_sku,
                product_type=cast(ProductType, hr.product_type),
                variant_attributes=hr.variant_attributes,
                title=hr.title,
                is_active=False,
            )
        )
    return candidates


async def load_ads_catalog_candidates(
    session: AsyncSession,
    eligible_source_codes: Sequence[str],
) -> tuple[AdsCatalogCandidate, ...]:
    """Load current and historical SKU-bearing catalog candidates for Google Ads."""
    if not eligible_source_codes:
        return ()
    stmt = (
        select(
            SourceProductModel.id,
            SourceProductModel.canonical_product_id,
            CanonicalProductModel.title,
            SourceSystemModel.code,
            SourceProductModel.external_id,
            SourceProductModel.sku,
            SourceProductModel.is_active,
        )
        .join(SourceSystemModel, SourceSystemModel.id == SourceProductModel.source_system_id)
        .join(
            CanonicalProductModel,
            CanonicalProductModel.id == SourceProductModel.canonical_product_id,
        )
        .where(
            SourceSystemModel.code.in_(list(eligible_source_codes)),
            SourceProductModel.sku.is_not(None),
            SourceProductModel.sku != "",
        )
        .order_by(SourceProductModel.id.asc())
    )
    rows = (await session.execute(stmt)).all()
    candidates: list[AdsCatalogCandidate] = []
    seen_sp_upper: set[tuple[int, str]] = set()
    for row in rows:
        norm_upper = normalize_sku_with_policy(row[5], "upper_trimmed")
        if norm_upper is not None:
            seen_sp_upper.add((int(row[0]), norm_upper))
        candidates.append(
            AdsCatalogCandidate(
                source_product_id=row[0],
                canonical_product_id=row[1],
                canonical_title=row[2],
                source_code=row[3],
                external_id=row[4],
                sku=row[5],
                is_active=bool(row[6]),
            )
        )

    hist_stmt = (
        select(
            SourceProductIdentifierHistoryModel.source_product_id,
            SourceProductModel.canonical_product_id,
            CanonicalProductModel.title,
            SourceSystemModel.code,
            SourceProductModel.external_id,
            SourceProductIdentifierHistoryModel.sku,
        )
        .join(
            SourceProductModel,
            SourceProductIdentifierHistoryModel.source_product_id == SourceProductModel.id,
        )
        .join(
            SourceSystemModel,
            SourceSystemModel.id == SourceProductIdentifierHistoryModel.source_system_id,
        )
        .join(
            CanonicalProductModel,
            CanonicalProductModel.id == SourceProductModel.canonical_product_id,
        )
        .where(
            SourceSystemModel.code.in_(list(eligible_source_codes)),
            SourceProductIdentifierHistoryModel.sku.is_not(None),
            SourceProductIdentifierHistoryModel.sku != "",
        )
        .order_by(SourceProductIdentifierHistoryModel.id.asc())
    )
    hist_rows = (await session.execute(hist_stmt)).all()
    for hr in hist_rows:
        raw_hist_sku = hr[5]
        norm_upper = normalize_sku_with_policy(raw_hist_sku, "upper_trimmed")
        if norm_upper is None:
            continue
        key = (int(hr[0]), norm_upper)
        if key in seen_sp_upper:
            continue
        seen_sp_upper.add(key)
        candidates.append(
            AdsCatalogCandidate(
                source_product_id=hr[0],
                canonical_product_id=hr[1],
                canonical_title=hr[2],
                source_code=hr[3],
                external_id=hr[4],
                sku=raw_hist_sku,
                is_active=False,
            )
        )
    return tuple(candidates)
