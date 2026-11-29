import logging

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from product_intelligence.domain.health import DatabaseProbe

logger = logging.getLogger(__name__)


class SqlAlchemyDatabaseProbe(DatabaseProbe):
    """Database connectivity probe backed by SQLAlchemy AsyncSession."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def check(self) -> bool:
        """Execute a lightweight SELECT 1 query against PostgreSQL."""
        try:
            async with self._session_factory() as session:
                await session.execute(text("SELECT 1"))
        except (SQLAlchemyError, OSError) as exc:
            logger.warning("Database readiness check failed: %s", type(exc).__name__)
            return False
        return True
