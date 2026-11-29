from dataclasses import dataclass
from typing import Literal, Protocol

HealthState = Literal["ok", "degraded"]


@dataclass(frozen=True, slots=True)
class LivenessReport:
    """Result of a process liveness check."""

    status: Literal["ok"]


@dataclass(frozen=True, slots=True)
class ReadinessReport:
    """Result of an application readiness check including dependencies."""

    status: HealthState
    database_ok: bool
    detail: str


class DatabaseProbe(Protocol):
    """Port for verifying database connectivity."""

    async def check(self) -> bool:
        """Return True when the database is reachable and accepts queries."""
        ...
