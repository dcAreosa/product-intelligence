"""Central analytical request policies and execution-bound contracts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

DEFAULT_MAX_OVERVIEW_DAYS = 366
DEFAULT_MAX_COMPARISON_DAYS = 180
DEFAULT_MAX_COHORT_DAYS = 180
DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS = 10_000


class AnalyticalTimeoutError(RuntimeError):
    """Raised when an analytical query exceeds its bounded DB execution timeout."""


@dataclass(frozen=True, slots=True)
class AnalyticalWindowPolicy:
    """Configurable maximum inclusive calendar-day bounds per analytical workload."""

    max_overview_days: int = DEFAULT_MAX_OVERVIEW_DAYS
    max_comparison_days: int = DEFAULT_MAX_COMPARISON_DAYS
    max_cohort_days: int = DEFAULT_MAX_COHORT_DAYS

    def __post_init__(self) -> None:
        if self.max_overview_days < 1:
            raise ValueError("max_overview_days must be >= 1.")
        if self.max_comparison_days < 1:
            raise ValueError("max_comparison_days must be >= 1.")
        if self.max_cohort_days < 1:
            raise ValueError("max_cohort_days must be >= 1.")


def validate_inclusive_date_window(
    *,
    date_from: date,
    date_to: date,
    max_days: int,
    scope_label: str,
    error_cls: type[ValueError] = ValueError,
) -> int:
    """Validate ordering and maximum inclusive calendar days for an analytical window."""
    if max_days < 1:
        raise error_cls("Configured maximum reporting window must be >= 1 day.")
    if date_from > date_to:
        raise error_cls(f"date_from ({date_from}) must be <= date_to ({date_to}).")
    inclusive_days = (date_to - date_from).days + 1
    if inclusive_days > max_days:
        raise error_cls(
            f"Requested {scope_label} reporting window of {inclusive_days} inclusive days "
            f"({date_from}..{date_to}) exceeds the maximum allowed {max_days} days."
        )
    return inclusive_days
