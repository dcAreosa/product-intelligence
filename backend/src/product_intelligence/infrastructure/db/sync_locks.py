"""Session-level PostgreSQL execution locks shared across worker and direct CLI commands."""

from __future__ import annotations

import asyncio
import contextlib
import zlib
from collections.abc import AsyncGenerator, Sequence
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from product_intelligence.domain.sync import (
    ExecutionLockKey,
    ExecutionLockManager,
    SyncLockConflictError,
)

# Dedicated session-level execution lock namespaces (distinct from xact lock namespaces 1..6)
LOCK_NS_CATALOGUE = 10
LOCK_NS_GSC_PROPERTY = 11
LOCK_NS_GA4_PROPERTY = 12
LOCK_NS_ADS_ACCOUNT = 13
LOCK_NS_GSC_OAUTH_TOKEN = 14


def _stable_signed_int32(value: str) -> int:
    """Deterministic signed 32-bit integer hash suitable for pg_try_advisory_lock(int4, int4)."""
    raw = zlib.crc32(value.encode("utf-8")) & 0xFFFFFFFF
    return raw - 0x100000000 if raw >= 0x80000000 else raw


def catalogue_lock_key(source_system_id: int, source_code: str) -> ExecutionLockKey:
    """Store-scoped lock covering WooCommerce products, metadata, localization, and maintenance."""
    return ExecutionLockKey(
        namespace=LOCK_NS_CATALOGUE,
        key=int(source_system_id),
        label=f"catalogue:{source_code}",
    )


def gsc_property_lock_key(gsc_property_id: int, property_code: str) -> ExecutionLockKey:
    """Property-scoped lock for GSC Search Analytics ingestion."""
    return ExecutionLockKey(
        namespace=LOCK_NS_GSC_PROPERTY,
        key=int(gsc_property_id),
        label=f"gsc:{property_code}",
    )


def gsc_token_file_lock_key(token_path: str | Path) -> ExecutionLockKey:
    """Shared lock coordinating GSC OAuth refresh-token writes across properties sharing a file."""
    resolved = str(Path(token_path).expanduser().resolve())
    return ExecutionLockKey(
        namespace=LOCK_NS_GSC_OAUTH_TOKEN,
        key=_stable_signed_int32(resolved),
        label=f"gsc_oauth_token:{Path(resolved).name}",
    )


def ga4_property_lock_key(analytics_property_id: int, property_code: str) -> ExecutionLockKey:
    """Property-scoped lock for GA4 Data API ingestion."""
    return ExecutionLockKey(
        namespace=LOCK_NS_GA4_PROPERTY,
        key=int(analytics_property_id),
        label=f"ga4:{property_code}",
    )


def ads_account_lock_key(ads_account_id: int, account_code: str) -> ExecutionLockKey:
    """Account-scoped lock for Google Ads campaign/product ingestion."""
    return ExecutionLockKey(
        namespace=LOCK_NS_ADS_ACCOUNT,
        key=int(ads_account_id),
        label=f"ads:{account_code}",
    )


class PostgresExecutionLockManager(ExecutionLockManager):
    """Acquires PostgreSQL session-level advisory locks on a dedicated non-pooled connection.

    Using a dedicated ``NullPool`` connection per ``acquire()`` call guarantees:
    1. A connection with retained advisory locks is NEVER returned to the shared session pool.
    2. Locks are acquired in sorted deterministic order (preventing deadlocks).
    3. Locks are explicitly unlocked and the connection is closed on normal exit, exception,
       or ``asyncio.CancelledError``.
    """

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url

    @contextlib.asynccontextmanager
    async def acquire(self, locks: Sequence[ExecutionLockKey]) -> AsyncGenerator[None]:
        if not locks:
            yield
            return

        # Deduplicate and sort deterministically by (namespace, key) to avoid deadlocks/nesting
        unique_locks: dict[tuple[int, int], ExecutionLockKey] = {}
        for lk in locks:
            unique_locks[(lk.namespace, lk.key)] = lk
        ordered_locks = [unique_locks[k] for k in sorted(unique_locks.keys())]

        engine: AsyncEngine = create_async_engine(
            self._database_url,
            poolclass=NullPool,
        )
        acquired: list[ExecutionLockKey] = []
        conn: AsyncConnection | None = None
        try:
            conn = await engine.connect()
            # Ensure autocommit so session-level advisory locks are outside any open transaction
            await conn.execution_options(isolation_level="AUTOCOMMIT")

            for lk in ordered_locks:
                got = bool(
                    await conn.scalar(
                        text("SELECT pg_try_advisory_lock(:ns, :key)"),
                        {"ns": lk.namespace, "key": lk.key},
                    )
                )
                if not got:
                    raise SyncLockConflictError(
                        f"Execution lock already held for {lk.label} "
                        f"(ns={lk.namespace}, key={lk.key}); refusing overlapping execution."
                    )
                acquired.append(lk)

            yield
        finally:
            if conn is not None:
                for lk in reversed(acquired):
                    with contextlib.suppress(BaseException):
                        await asyncio.shield(
                            conn.execute(
                                text("SELECT pg_advisory_unlock(:ns, :key)"),
                                {"ns": lk.namespace, "key": lk.key},
                            )
                        )
                with contextlib.suppress(BaseException):
                    await asyncio.shield(conn.close())
            with contextlib.suppress(BaseException):
                await asyncio.shield(engine.dispose())
