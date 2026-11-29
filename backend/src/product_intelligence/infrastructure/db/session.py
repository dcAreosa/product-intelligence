from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from product_intelligence.domain.policies import (
    DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS,
    AnalyticalTimeoutError,
)


def _is_statement_timeout_error(exc: DBAPIError) -> bool:
    orig = getattr(exc, "orig", None)
    if orig is None:
        return False
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if sqlstate == "57014":
        return True
    orig_name = type(orig).__name__.lower()
    if "querycanceled" in orig_name:
        return True
    return "statement timeout" in str(orig).lower()


@asynccontextmanager
async def open_readonly_session(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    statement_timeout_ms: int | None = DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS,
) -> AsyncGenerator[AsyncSession]:
    """Open a read-only transaction with an optional PostgreSQL statement timeout."""
    async with session_factory() as session, session.begin():
        await session.execute(text("SET TRANSACTION READ ONLY"))
        if statement_timeout_ms is not None and statement_timeout_ms > 0:
            await session.execute(
                text("SELECT set_config('statement_timeout', :timeout_ms, true)"),
                {"timeout_ms": str(int(statement_timeout_ms))},
            )
        try:
            yield session
        except DBAPIError as exc:
            if _is_statement_timeout_error(exc):
                raise AnalyticalTimeoutError(
                    "Analytical query exceeded the configured database statement timeout."
                ) from exc
            raise


class DatabaseManager:
    """Manages the SQLAlchemy async engine and session factory."""

    def __init__(self, database_url: str) -> None:
        self._engine: AsyncEngine = create_async_engine(
            database_url,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
        )
        self._session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            bind=self._engine,
            expire_on_commit=False,
            autoflush=False,
        )

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession]:
        """Return the configured async session factory."""
        return self._session_factory

    async def dispose(self) -> None:
        """Close all pooled database connections."""
        await self._engine.dispose()
