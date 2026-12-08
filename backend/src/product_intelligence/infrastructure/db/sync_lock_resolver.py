"""Helper functions resolving PostgreSQL session-level execution lock keys for targets."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from product_intelligence.domain.sync import ExecutionLockKey
from product_intelligence.infrastructure.db.models import (
    AdsAccountModel,
    AnalyticsPropertyModel,
    GscPropertyModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.sync_locks import (
    ads_account_lock_key,
    catalogue_lock_key,
    ga4_property_lock_key,
    gsc_property_lock_key,
    gsc_token_file_lock_key,
)


async def resolve_catalogue_lock_keys(
    session_factory: async_sessionmaker[AsyncSession],
    source_code: str,
) -> tuple[ExecutionLockKey, ...]:
    """Resolve store-scoped catalogue execution lock(s); supports 'all' for maintenance."""
    cleaned = source_code.strip()
    async with session_factory() as session:
        if cleaned == "all":
            rows = (
                await session.execute(
                    select(SourceSystemModel.id, SourceSystemModel.code).order_by(
                        SourceSystemModel.id.asc()
                    )
                )
            ).all()
            return tuple(catalogue_lock_key(int(r.id), str(r.code)) for r in rows)
        row = (
            await session.execute(
                select(SourceSystemModel.id, SourceSystemModel.code).where(
                    SourceSystemModel.code == cleaned
                )
            )
        ).first()
        if row is None:
            return ()
        return (catalogue_lock_key(int(row.id), str(row.code)),)


async def resolve_gsc_lock_keys(
    session_factory: async_sessionmaker[AsyncSession],
    property_code: str,
    *,
    token_path: str | None = None,
) -> tuple[ExecutionLockKey, ...]:
    """Resolve property lock plus shared OAuth token-file lock for GSC operations."""
    keys: list[ExecutionLockKey] = []
    if token_path and token_path.strip():
        keys.append(gsc_token_file_lock_key(token_path))
    async with session_factory() as session:
        row = (
            await session.execute(
                select(GscPropertyModel.id, GscPropertyModel.property_code).where(
                    GscPropertyModel.property_code == property_code.strip()
                )
            )
        ).first()
        if row is not None:
            keys.append(gsc_property_lock_key(int(row.id), str(row.property_code)))
    return tuple(keys)


async def resolve_ga4_lock_keys(
    session_factory: async_sessionmaker[AsyncSession],
    property_code: str,
) -> tuple[ExecutionLockKey, ...]:
    """Resolve GA4 property execution lock."""
    async with session_factory() as session:
        row = (
            await session.execute(
                select(AnalyticsPropertyModel.id, AnalyticsPropertyModel.property_code).where(
                    AnalyticsPropertyModel.property_code == property_code.strip()
                )
            )
        ).first()
        if row is None:
            return ()
        return (ga4_property_lock_key(int(row.id), str(row.property_code)),)


async def resolve_ads_lock_keys(
    session_factory: async_sessionmaker[AsyncSession],
    account_code: str,
) -> tuple[ExecutionLockKey, ...]:
    """Resolve Google Ads account execution lock."""
    async with session_factory() as session:
        row = (
            await session.execute(
                select(AdsAccountModel.id, AdsAccountModel.account_code).where(
                    AdsAccountModel.account_code == account_code.strip()
                )
            )
        ).first()
        if row is None:
            return ()
        return (ads_account_lock_key(int(row.id), str(row.account_code)),)
