from product_intelligence.application.health_service import HealthService
from product_intelligence.domain.health import DatabaseProbe


class HealthyProbeStub(DatabaseProbe):
    """Stub probe simulating a reachable database."""

    async def check(self) -> bool:
        return True


class FailingProbeStub(DatabaseProbe):
    """Stub probe simulating an unreachable database."""

    async def check(self) -> bool:
        return False


def test_check_liveness_returns_ok() -> None:
    service = HealthService(db_probe=HealthyProbeStub())
    report = service.check_liveness()
    assert report.status == "ok"


async def test_check_readiness_returns_ok_when_database_is_healthy() -> None:
    service = HealthService(db_probe=HealthyProbeStub())
    report = await service.check_readiness()
    assert report.status == "ok"
    assert report.database_ok is True


async def test_check_readiness_returns_degraded_when_database_fails() -> None:
    service = HealthService(db_probe=FailingProbeStub())
    report = await service.check_readiness()
    assert report.status == "degraded"
    assert report.database_ok is False
