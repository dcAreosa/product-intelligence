"""Read-only SQLAlchemy session and request-local lookup cache for intelligence queries."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from product_intelligence.domain.ads import AdsCatalogCandidate
from product_intelligence.domain.analytics import CatalogAttributionCandidate
from product_intelligence.domain.gsc import GscCatalogCandidate, GscUrlAliasRecord
from product_intelligence.domain.intelligence_ports import (
    AnalyticalReadContext,
    AnalyticalReadScopeProvider,
)
from product_intelligence.domain.policies import DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS
from product_intelligence.infrastructure.db.session import open_readonly_session


@dataclass(slots=True)
class SliceLookupCache:
    """Request-local memoization across multi-slice comparisons on one readonly session."""

    gsc_lookup: (
        tuple[
            frozenset[str],
            dict[str, list[GscCatalogCandidate]],
            dict[str, list[GscUrlAliasRecord]],
        ]
        | None
    ) = None
    ga4_candidates: list[CatalogAttributionCandidate] | None = None
    ga4_cand_by_sku: dict[str, list[CatalogAttributionCandidate]] | None = None
    ga4_cand_by_ext: dict[str, list[CatalogAttributionCandidate]] | None = None
    ads_sku_index: dict[str, list[AdsCatalogCandidate]] | None = None


@dataclass(slots=True)
class SqlAlchemyAnalyticalReadContext:
    """Concrete SQLAlchemy read session paired with a request-local lookup cache."""

    session: AsyncSession
    cache: SliceLookupCache


def require_sqlalchemy_context(ctx: AnalyticalReadContext) -> SqlAlchemyAnalyticalReadContext:
    """Narrow an opaque domain AnalyticalReadContext handle to its SQLAlchemy state."""
    if not isinstance(ctx, SqlAlchemyAnalyticalReadContext):
        raise TypeError(
            "SqlAlchemy intelligence readers require a SqlAlchemyAnalyticalReadContext."
        )
    return ctx


class SqlAlchemyAnalyticalReadScope(AnalyticalReadScopeProvider):
    """Provides bounded read-only SQLAlchemy sessions with request-local slice caches."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        statement_timeout_ms: int = DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS,
    ) -> None:
        self._session_factory = session_factory
        self._statement_timeout_ms = statement_timeout_ms

    @asynccontextmanager
    async def open_readonly(self) -> AsyncGenerator[AnalyticalReadContext]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            yield SqlAlchemyAnalyticalReadContext(
                session=session,
                cache=SliceLookupCache(),
            )
