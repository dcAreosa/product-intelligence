"""Pure domain planning for bounded watermarks, analytical coverage, gap recovery, and schedules."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from product_intelligence.domain.sync import (
    DateInterval,
    SyncDatasetKind,
    SyncJobMode,
    SyncValidationError,
)

OPERATIONAL_SCHEDULE_TIMEZONE = "Europe/Madrid"
GSC_REPORTING_TIMEZONE = "America/Los_Angeles"


@dataclass(frozen=True, slots=True)
class SyncSchedulePolicy:
    """Validated per-dataset synchronization policy (config/CLI driven, DST-aware)."""

    schedule_timezone: str = OPERATIONAL_SCHEDULE_TIMEZONE
    interval_minutes: int | None = None
    daily_hour: int | None = None
    daily_minute: int = 0
    overlap_minutes: int = 15
    rolling_window_days: int | None = None
    availability_lag_days: int = 1
    max_window_days: int = 30
    max_catchup_days: int = 30
    max_attempts: int = 3

    def __post_init__(self) -> None:
        try:
            ZoneInfo(self.schedule_timezone)
        except Exception as exc:
            raise SyncValidationError(
                f"Invalid schedule_timezone '{self.schedule_timezone}'."
            ) from exc
        if self.interval_minutes is not None and not (5 <= self.interval_minutes <= 1440):
            raise SyncValidationError("interval_minutes must be between 5 and 1440.")
        if self.daily_hour is not None and not (0 <= self.daily_hour <= 23):
            raise SyncValidationError("daily_hour must be between 0 and 23.")
        if not (0 <= self.daily_minute <= 59):
            raise SyncValidationError("daily_minute must be between 0 and 59.")
        if not (0 <= self.overlap_minutes <= 180):
            raise SyncValidationError("overlap_minutes must be between 0 and 180.")
        if self.rolling_window_days is not None and not (1 <= self.rolling_window_days <= 90):
            raise SyncValidationError("rolling_window_days must be between 1 and 90.")
        if not (0 <= self.availability_lag_days <= 14):
            raise SyncValidationError("availability_lag_days must be between 0 and 14.")
        if not (1 <= self.max_window_days <= 90):
            raise SyncValidationError("max_window_days must be between 1 and 90.")
        if not (1 <= self.max_catchup_days <= 180):
            raise SyncValidationError("max_catchup_days must be between 1 and 180.")
        if not (1 <= self.max_attempts <= 5):
            raise SyncValidationError("max_attempts must be between 1 and 5.")

    def to_dict(self) -> dict[str, object]:
        return {
            "schedule_timezone": self.schedule_timezone,
            "interval_minutes": self.interval_minutes,
            "daily_hour": self.daily_hour,
            "daily_minute": self.daily_minute,
            "overlap_minutes": self.overlap_minutes,
            "rolling_window_days": self.rolling_window_days,
            "availability_lag_days": self.availability_lag_days,
            "max_window_days": self.max_window_days,
            "max_catchup_days": self.max_catchup_days,
            "max_attempts": self.max_attempts,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, object] | None) -> SyncSchedulePolicy:
        if not raw:
            return cls()
        return cls(
            schedule_timezone=str(raw.get("schedule_timezone") or OPERATIONAL_SCHEDULE_TIMEZONE),
            interval_minutes=(
                int(str(raw["interval_minutes"]))
                if raw.get("interval_minutes") is not None
                else None
            ),
            daily_hour=(int(str(raw["daily_hour"])) if raw.get("daily_hour") is not None else None),
            daily_minute=int(str(raw.get("daily_minute", 0))),
            overlap_minutes=int(str(raw.get("overlap_minutes", 15))),
            rolling_window_days=(
                int(str(raw["rolling_window_days"]))
                if raw.get("rolling_window_days") is not None
                else None
            ),
            availability_lag_days=int(str(raw.get("availability_lag_days", 1))),
            max_window_days=int(str(raw.get("max_window_days", 30))),
            max_catchup_days=int(str(raw.get("max_catchup_days", 30))),
            max_attempts=int(str(raw.get("max_attempts", 3))),
        )


def default_policy_for_dataset(dataset_kind: SyncDatasetKind) -> SyncSchedulePolicy:
    """Return the product-owner approved default policy for a dataset kind."""
    if dataset_kind == "woocommerce_products":
        return SyncSchedulePolicy(
            schedule_timezone=OPERATIONAL_SCHEDULE_TIMEZONE,
            interval_minutes=30,
            daily_hour=2,
            daily_minute=0,
            overlap_minutes=15,
            max_attempts=3,
        )
    if dataset_kind == "woocommerce_metadata":
        return SyncSchedulePolicy(
            schedule_timezone=OPERATIONAL_SCHEDULE_TIMEZONE,
            daily_hour=2,
            daily_minute=30,
            max_attempts=3,
        )
    if dataset_kind == "wpml_localization":
        return SyncSchedulePolicy(
            schedule_timezone=OPERATIONAL_SCHEDULE_TIMEZONE,
            daily_hour=2,
            daily_minute=45,
            max_attempts=3,
        )
    if dataset_kind == "gsc":
        return SyncSchedulePolicy(
            schedule_timezone=OPERATIONAL_SCHEDULE_TIMEZONE,
            daily_hour=4,
            daily_minute=0,
            rolling_window_days=5,  # T-7..T-3 inclusive (5 days)
            availability_lag_days=3,
            max_window_days=30,
            max_catchup_days=30,
            max_attempts=3,
        )
    if dataset_kind == "ga4":
        return SyncSchedulePolicy(
            schedule_timezone=OPERATIONAL_SCHEDULE_TIMEZONE,
            daily_hour=4,
            daily_minute=15,
            rolling_window_days=7,  # T-7..T-1 inclusive (7 days)
            availability_lag_days=1,
            max_window_days=30,
            max_catchup_days=30,
            max_attempts=3,
        )
    return SyncSchedulePolicy(
        schedule_timezone=OPERATIONAL_SCHEDULE_TIMEZONE,
        daily_hour=4,
        daily_minute=30,
        rolling_window_days=30,  # T-30..T-1 inclusive (30 days conversion lag)
        availability_lag_days=1,
        max_window_days=30,
        max_catchup_days=30,
        max_attempts=3,
    )


def merge_coverage_intervals(intervals: Sequence[DateInterval]) -> tuple[DateInterval, ...]:
    """Deterministically merge overlapping or adjacent inclusive [start, end] intervals."""
    if not intervals:
        return ()
    ordered = sorted(intervals, key=lambda iv: (iv.start, iv.end))
    merged: list[DateInterval] = [ordered[0]]
    for current in ordered[1:]:
        prev = merged[-1]
        if current.start <= prev.end + timedelta(days=1):
            merged[-1] = DateInterval(start=prev.start, end=max(prev.end, current.end))
        else:
            merged.append(current)
    return tuple(merged)


def intersect_coverage_intervals(
    left: Sequence[DateInterval],
    right: Sequence[DateInterval],
) -> tuple[DateInterval, ...]:
    """Return the exact intersection of two interval sets (e.g., Ads campaign ∩ product)."""
    a = merge_coverage_intervals(left)
    b = merge_coverage_intervals(right)
    out: list[DateInterval] = []
    i = j = 0
    while i < len(a) and j < len(b):
        start = max(a[i].start, b[j].start)
        end = min(a[i].end, b[j].end)
        if start <= end:
            out.append(DateInterval(start=start, end=end))
        if a[i].end < b[j].end:
            i += 1
        else:
            j += 1
    return tuple(out)


def find_missing_intervals(
    *,
    managed_start: date,
    target_end: date,
    covered_intervals: Sequence[DateInterval],
) -> tuple[DateInterval, ...]:
    """Return all uncovered intervals (internal gaps + trailing outage dates) in [start, end]."""
    if managed_start > target_end:
        return ()
    merged = merge_coverage_intervals(covered_intervals)
    missing: list[DateInterval] = []
    cursor = managed_start
    for iv in merged:
        if iv.end < cursor:
            continue
        if iv.start > target_end:
            break
        if iv.start > cursor:
            missing.append(
                DateInterval(start=cursor, end=min(iv.start - timedelta(days=1), target_end))
            )
        cursor = max(cursor, iv.end + timedelta(days=1))
        if cursor > target_end:
            break
    if cursor <= target_end:
        missing.append(DateInterval(start=cursor, end=target_end))
    return tuple(missing)


def chunk_date_interval(
    interval: DateInterval,
    *,
    max_days: int,
) -> tuple[DateInterval, ...]:
    """Split an interval into bounded chunks of at most max_days inclusive."""
    if max_days < 1:
        raise SyncValidationError("max_days must be >= 1.")
    chunks: list[DateInterval] = []
    cursor = interval.start
    while cursor <= interval.end:
        chunk_end = min(cursor + timedelta(days=max_days - 1), interval.end)
        chunks.append(DateInterval(start=cursor, end=chunk_end))
        cursor = chunk_end + timedelta(days=1)
    return tuple(chunks)


@dataclass(frozen=True, slots=True)
class PlannedAnalyticalAcquisition:
    """One bounded analytical acquisition window with explicit classification."""

    mode: Literal["rolling", "gap_recovery", "backfill"]
    window: DateInterval
    reason: str


@dataclass(frozen=True, slots=True)
class AnalyticalSyncPlan:
    """Complete analytical sync plan separating rolling refresh, outage catch-up, and gaps."""

    reporting_timezone: str
    reference_local_date: date
    target_available_end: date
    managed_history_start: date | None
    covered_intervals: tuple[DateInterval, ...]
    internal_gaps: tuple[DateInterval, ...]
    trailing_missing: DateInterval | None
    planned_acquisitions: tuple[PlannedAnalyticalAcquisition, ...]
    truncated_by_catchup_cap: bool = False


def resolve_reporting_today(
    *,
    now_utc: datetime,
    reporting_timezone: str,
) -> date:
    """Resolve current reporting date in the analytical source's authoritative timezone."""
    utc_dt = now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
    return utc_dt.astimezone(ZoneInfo(reporting_timezone)).date()


def plan_analytical_sync_windows(
    *,
    now_utc: datetime,
    reporting_timezone: str,
    policy: SyncSchedulePolicy,
    covered_intervals: Sequence[DateInterval],
    managed_history_start: date | None,
) -> AnalyticalSyncPlan:
    """Plan bounded analytical acquisitions covering rolling refresh, outages, and internal gaps.

    Never automatically backfills unbounded history prior to ``managed_history_start``.
    """
    local_today = resolve_reporting_today(now_utc=now_utc, reporting_timezone=reporting_timezone)
    target_end = local_today - timedelta(days=policy.availability_lag_days)
    rolling_days = policy.rolling_window_days or 7
    rolling_start = target_end - timedelta(days=rolling_days - 1)
    merged = merge_coverage_intervals(covered_intervals)

    effective_managed_start = managed_history_start
    if effective_managed_start is None and merged:
        effective_managed_start = merged[0].start

    missing_all: tuple[DateInterval, ...] = ()
    if effective_managed_start is not None and effective_managed_start <= target_end:
        missing_all = find_missing_intervals(
            managed_start=effective_managed_start,
            target_end=target_end,
            covered_intervals=merged,
        )

    latest_covered_end = merged[-1].end if merged else None
    internal_gaps: list[DateInterval] = []
    trailing_missing: DateInterval | None = None
    for m in missing_all:
        if latest_covered_end is not None and m.end < latest_covered_end:
            internal_gaps.append(m)
        elif m.end == target_end and (latest_covered_end is None or m.start > latest_covered_end):
            trailing_missing = m
        else:
            internal_gaps.append(m)

    planned: list[PlannedAnalyticalAcquisition] = []
    budget_remaining = policy.max_catchup_days
    truncated = False

    # 1. Recover internal gaps within managed historical horizon (most recent gaps first)
    for gap in reversed(internal_gaps):
        if budget_remaining <= 0:
            truncated = True
            break
        bounded_start = max(gap.start, gap.end - timedelta(days=budget_remaining - 1))
        if bounded_start > gap.start:
            truncated = True
        bounded_gap = DateInterval(start=bounded_start, end=gap.end)
        for chunk in chunk_date_interval(bounded_gap, max_days=policy.max_window_days):
            planned.append(
                PlannedAnalyticalAcquisition(
                    mode="gap_recovery",
                    window=chunk,
                    reason=(
                        f"Recover internal missing interval {gap.start.isoformat()}.."
                        f"{gap.end.isoformat()} within managed horizon"
                    ),
                )
            )
            budget_remaining -= chunk.day_count

    # 2. Normal rolling refresh + trailing outage catch-up
    if trailing_missing is not None and trailing_missing.start < rolling_start:
        # Outage exceeded normal rolling window: extend lower bound within catch-up cap
        if budget_remaining <= 0:
            effective_start = rolling_start
            truncated = True
        else:
            max_span = max(rolling_days, budget_remaining)
            effective_start = max(
                trailing_missing.start,
                target_end - timedelta(days=max_span - 1),
            )
            if effective_start > trailing_missing.start:
                truncated = True
        for chunk in chunk_date_interval(
            DateInterval(start=effective_start, end=target_end),
            max_days=policy.max_window_days,
        ):
            planned.append(
                PlannedAnalyticalAcquisition(
                    mode="rolling",
                    window=chunk,
                    reason=(
                        "Outage catch-up + rolling reconciliation window "
                        f"({reporting_timezone}, lag={policy.availability_lag_days}d)"
                    ),
                )
            )
    else:
        rolling_window = DateInterval(
            start=max(rolling_start, effective_managed_start)
            if effective_managed_start is not None and effective_managed_start > rolling_start
            else rolling_start,
            end=target_end,
        )
        planned.append(
            PlannedAnalyticalAcquisition(
                mode="rolling",
                window=rolling_window,
                reason=(
                    f"Normal {rolling_days}d rolling reconciliation window "
                    f"({reporting_timezone}, lag={policy.availability_lag_days}d)"
                ),
            )
        )

    return AnalyticalSyncPlan(
        reporting_timezone=reporting_timezone,
        reference_local_date=local_today,
        target_available_end=target_end,
        managed_history_start=effective_managed_start,
        covered_intervals=merged,
        internal_gaps=tuple(internal_gaps),
        trailing_missing=trailing_missing,
        planned_acquisitions=tuple(planned),
        truncated_by_catchup_cap=truncated,
    )


@dataclass(frozen=True, slots=True)
class WooCommerceAcquisitionPlan:
    """Planned bounded WooCommerce product acquisition (incremental or required complete)."""

    mode: Literal["incremental", "complete"]
    modified_after: datetime | None
    modified_before: datetime | None
    reason: str


def plan_woocommerce_acquisition(
    *,
    now_utc: datetime,
    watermark_at: datetime | None,
    policy: SyncSchedulePolicy,
) -> WooCommerceAcquisitionPlan:
    """Plan bounded [modified_after, modified_before] incremental sync or require complete."""
    upper = (
        now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
    ).replace(microsecond=0)
    if watermark_at is None:
        return WooCommerceAcquisitionPlan(
            mode="complete",
            modified_after=None,
            modified_before=None,
            reason=(
                "No reliable durable watermark exists; a complete managed reconciliation is "
                "required before normal incremental acquisition."
            ),
        )
    wm_utc = (
        watermark_at.replace(tzinfo=UTC)
        if watermark_at.tzinfo is None
        else watermark_at.astimezone(UTC)
    ).replace(microsecond=0)
    lower = wm_utc - timedelta(minutes=policy.overlap_minutes)
    if lower >= upper:
        lower = upper - timedelta(minutes=max(1, policy.overlap_minutes))
    return WooCommerceAcquisitionPlan(
        mode="incremental",
        modified_after=lower,
        modified_before=upper,
        reason=(
            f"Bounded best-effort incremental interval [{lower.isoformat()}, {upper.isoformat()}] "
            f"(overlap={policy.overlap_minutes}m)"
        ),
    )


def compute_next_scheduled_at(
    *,
    now_utc: datetime,
    policy: SyncSchedulePolicy,
) -> datetime | None:
    """Compute the next DST-aware scheduled execution timestamp in UTC."""
    utc_now = now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
    tz = ZoneInfo(policy.schedule_timezone)

    if policy.interval_minutes is not None:
        # Align to clean minute boundaries in UTC
        epoch_minutes = int(utc_now.timestamp() // 60)
        next_slot_minutes = (
            (epoch_minutes // policy.interval_minutes) + 1
        ) * policy.interval_minutes
        return datetime.fromtimestamp(next_slot_minutes * 60, tz=UTC)

    if policy.daily_hour is not None:
        local_now = utc_now.astimezone(tz)
        candidate_local = datetime.combine(
            local_now.date(),
            time(hour=policy.daily_hour, minute=policy.daily_minute),
            tzinfo=tz,
        )
        if candidate_local <= local_now:
            candidate_local = datetime.combine(
                local_now.date() + timedelta(days=1),
                time(hour=policy.daily_hour, minute=policy.daily_minute),
                tzinfo=tz,
            )
        return candidate_local.astimezone(UTC)

    return None


def mode_supersedes(incoming: SyncJobMode, existing_queued: SyncJobMode) -> bool:
    """Return True when an incoming job mode supersedes a narrower queued job on the same target."""
    return (incoming in ("complete", "tax_reconcile") and existing_queued == "incremental") or (
        incoming == "tax_reconcile" and existing_queued in ("complete", "metadata")
    )


def mode_covered_by(incoming: SyncJobMode, existing_queued: SyncJobMode) -> bool:
    """Return True when an already-queued job is equivalent to or broader than incoming."""
    return (
        incoming == existing_queued
        or (incoming == "incremental" and existing_queued in ("complete", "tax_reconcile"))
        or (incoming in ("complete", "metadata") and existing_queued == "tax_reconcile")
    )
