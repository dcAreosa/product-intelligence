from product_intelligence.domain.health import (
    DatabaseProbe,
    LivenessReport,
    ReadinessReport,
)


class HealthService:
    """Application service for liveness and readiness checks."""

    def __init__(self, db_probe: DatabaseProbe) -> None:
        self._db_probe = db_probe

    def check_liveness(self) -> LivenessReport:
        """Report that the API process is running."""
        return LivenessReport(status="ok")

    async def check_readiness(self) -> ReadinessReport:
        """Verify critical dependencies before serving traffic."""
        db_ok = await self._db_probe.check()
        if db_ok:
            return ReadinessReport(
                status="ok",
                database_ok=True,
                detail="All dependencies are healthy.",
            )
        return ReadinessReport(
            status="degraded",
            database_ok=False,
            detail="Database connectivity check failed.",
        )
