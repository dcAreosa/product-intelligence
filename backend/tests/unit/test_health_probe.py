from types import TracebackType
from typing import cast

from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from product_intelligence.infrastructure.db.health_probe import SqlAlchemyDatabaseProbe


class _FakeSession:
    def __init__(self, exc: Exception | None = None) -> None:
        self._exc = exc

    async def execute(self, _statement: object) -> None:
        if self._exc is not None:
            raise self._exc


class _FakeSessionContext:
    def __init__(
        self,
        session: _FakeSession | None = None,
        enter_exc: Exception | None = None,
    ) -> None:
        self._session = session or _FakeSession()
        self._enter_exc = enter_exc

    async def __aenter__(self) -> _FakeSession:
        if self._enter_exc is not None:
            raise self._enter_exc
        return self._session

    async def __aexit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc: BaseException | None,
        _tb: TracebackType | None,
    ) -> None:
        return None


async def test_sqlalchemy_probe_returns_true_on_successful_query() -> None:
    factory = cast(async_sessionmaker[AsyncSession], lambda: _FakeSessionContext())
    probe = SqlAlchemyDatabaseProbe(factory)
    assert await probe.check() is True


async def test_sqlalchemy_probe_returns_false_on_sqlalchemy_error() -> None:
    err = OperationalError("SELECT 1", {}, Exception("db error"))
    factory = cast(
        async_sessionmaker[AsyncSession],
        lambda: _FakeSessionContext(session=_FakeSession(exc=err)),
    )
    probe = SqlAlchemyDatabaseProbe(factory)
    assert await probe.check() is False


async def test_sqlalchemy_probe_returns_false_on_connection_os_error() -> None:
    factory = cast(
        async_sessionmaker[AsyncSession],
        lambda: _FakeSessionContext(enter_exc=OSError("Connection refused")),
    )
    probe = SqlAlchemyDatabaseProbe(factory)
    assert await probe.check() is False
