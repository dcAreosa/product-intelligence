"""DB-watermark-validated bounded in-process cache for GSC URL lookup indexes."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import String, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from product_intelligence.domain.gsc import (
    GscCatalogCandidate,
    GscUrlAliasRecord,
    build_gsc_lookup_index,
)
from product_intelligence.infrastructure.db.catalog_lookups import (
    load_gsc_catalog_candidates,
    load_gsc_url_aliases,
)
from product_intelligence.infrastructure.db.models import (
    CanonicalProductModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)

GscLookupCacheKey = tuple[tuple[str, ...], tuple[str, ...]]
# (sp_count, sp_digest, cp_count, cp_digest, alias_count, alias_digest)
GscIdentityWatermark = tuple[int, int, int, int, int, int]


@dataclass(frozen=True, slots=True)
class CachedGscLookupIndex:
    """Immutable built GSC URL lookup index paired with its committed DB content digest."""

    watermark: GscIdentityWatermark
    direct_by_path: dict[str, list[GscCatalogCandidate]]
    alias_by_path: dict[str, list[GscUrlAliasRecord]]


async def fetch_gsc_identity_watermark(
    session: AsyncSession,
    eligible_source_codes: Sequence[str],
) -> GscIdentityWatermark:
    """Compute an order-independent 64-bit content digest of all GSC-indexed identity columns.

    Hashes every indexed column of source_products, canonical_products, and
    source_product_url_aliases via PostgreSQL BIT_XOR(hashtextextended(...)).
    Detects permalink replacements, canonical_product_id swaps (even preserving SUM),
    canonical title edits, alias activation/ownership/URL changes, and any catalog or
    localization sync without relying on timestamps or TTLs.
    """
    codes = list(eligible_source_codes)

    sp_expr = (
        cast(SourceProductModel.id, String)
        + "|"
        + cast(SourceProductModel.canonical_product_id, String)
        + "|"
        + func.coalesce(SourceProductModel.permalink, "")
        + "|"
        + func.coalesce(SourceProductModel.sku, "")
        + "|"
        + func.coalesce(SourceProductModel.external_id, "")
        + "|"
        + func.coalesce(SourceProductModel.language_code, "")
    )
    sp_row = (
        await session.execute(
            select(
                func.count(SourceProductModel.id),
                func.coalesce(func.bit_xor(func.hashtextextended(sp_expr, 0)), 0),
            )
            .join(SourceSystemModel, SourceProductModel.source_system_id == SourceSystemModel.id)
            .where(SourceSystemModel.code.in_(codes))
        )
    ).one()

    cp_expr = cast(CanonicalProductModel.id, String) + "|" + CanonicalProductModel.title
    cp_row = (
        await session.execute(
            select(
                func.count(CanonicalProductModel.id),
                func.coalesce(func.bit_xor(func.hashtextextended(cp_expr, 0)), 0),
            )
        )
    ).one()

    alias_expr = (
        cast(SourceProductUrlAliasModel.id, String)
        + "|"
        + cast(SourceProductUrlAliasModel.source_product_id, String)
        + "|"
        + SourceProductUrlAliasModel.normalized_path
        + "|"
        + func.coalesce(SourceProductUrlAliasModel.reference_url, "")
        + "|"
        + func.coalesce(SourceProductUrlAliasModel.language_code, "")
        + "|"
        + SourceProductUrlAliasModel.alias_type
        + "|"
        + SourceProductUrlAliasModel.provenance
        + "|"
        + cast(SourceProductUrlAliasModel.is_active, String)
    )
    alias_row = (
        await session.execute(
            select(
                func.count(SourceProductUrlAliasModel.id),
                func.coalesce(func.bit_xor(func.hashtextextended(alias_expr, 0)), 0),
            )
            .join(
                SourceSystemModel,
                SourceProductUrlAliasModel.source_system_id == SourceSystemModel.id,
            )
            .where(SourceSystemModel.code.in_(codes))
        )
    ).one()

    return (
        int(sp_row[0] or 0),
        int(sp_row[1] or 0),
        int(cp_row[0] or 0),
        int(cp_row[1] or 0),
        int(alias_row[0] or 0),
        int(alias_row[1] or 0),
    )


class GscLookupIndexCache:
    """Bounded LRU in-process cache validated against exact PostgreSQL identity content digests."""

    def __init__(self, *, max_entries: int = 16) -> None:
        self._max_entries = max(1, max_entries)
        self._entries: OrderedDict[GscLookupCacheKey, CachedGscLookupIndex] = OrderedDict()
        self._locks: dict[GscLookupCacheKey, asyncio.Lock] = {}

    def _lock_for(self, key: GscLookupCacheKey) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    def _prune_idle_locks(self) -> None:
        stale_keys = [
            k for k, lock in self._locks.items() if k not in self._entries and not lock.locked()
        ]
        for k in stale_keys:
            self._locks.pop(k, None)

    def clear(self) -> None:
        """Clear all cached entries and idle locks (used by tests)."""
        self._entries.clear()
        self._prune_idle_locks()

    def size(self) -> int:
        """Return current number of cached keys."""
        return len(self._entries)

    def lock_count(self) -> int:
        """Return current number of tracked per-key locks."""
        return len(self._locks)

    async def get_or_build(
        self,
        session: AsyncSession,
        *,
        eligible_source_codes: Sequence[str],
        allowed_catalog_hosts: frozenset[str],
    ) -> tuple[dict[str, list[GscCatalogCandidate]], dict[str, list[GscUrlAliasRecord]]]:
        """Return a content-digest-validated (direct_by_path, alias_by_path) lookup index.

        Under PostgreSQL READ COMMITTED isolation, verifies the identity digest both before
        and after loading candidates/aliases (seqlock double-check) so a concurrent write
        mid-build can never publish an index under an incompatible watermark.
        """
        if not eligible_source_codes:
            return {}, {}

        norm_sources = tuple(sorted({c for c in eligible_source_codes if c}))
        norm_hosts = tuple(sorted({h.lower() for h in allowed_catalog_hosts if h}))
        key: GscLookupCacheKey = (norm_sources, norm_hosts)

        watermark_before = await fetch_gsc_identity_watermark(session, norm_sources)
        cached = self._entries.get(key)
        if cached is not None and cached.watermark == watermark_before:
            self._entries.move_to_end(key)
            return cached.direct_by_path, cached.alias_by_path

        lock = self._lock_for(key)
        async with lock:
            # Re-check after acquiring lock to avoid redundant rebuild under concurrent requests
            watermark_before = await fetch_gsc_identity_watermark(session, norm_sources)
            cached = self._entries.get(key)
            if cached is not None and cached.watermark == watermark_before:
                self._entries.move_to_end(key)
                return cached.direct_by_path, cached.alias_by_path

            candidates = await load_gsc_catalog_candidates(session, norm_sources)
            aliases = await load_gsc_url_aliases(session, norm_sources)
            direct_by_path, alias_by_path = build_gsc_lookup_index(
                candidates=candidates,
                aliases=aliases,
                allowed_catalog_hosts=frozenset(norm_hosts),
            )
            watermark_after = await fetch_gsc_identity_watermark(session, norm_sources)
            if watermark_after == watermark_before:
                self._entries[key] = CachedGscLookupIndex(
                    watermark=watermark_after,
                    direct_by_path=direct_by_path,
                    alias_by_path=alias_by_path,
                )
                self._entries.move_to_end(key)
                while len(self._entries) > self._max_entries:
                    self._entries.popitem(last=False)

        self._prune_idle_locks()
        return direct_by_path, alias_by_path


_SHARED_GSC_LOOKUP_CACHE = GscLookupIndexCache(max_entries=16)


def get_shared_gsc_lookup_cache() -> GscLookupIndexCache:
    """Return the process-scoped bounded GSC lookup index cache."""
    return _SHARED_GSC_LOOKUP_CACHE
