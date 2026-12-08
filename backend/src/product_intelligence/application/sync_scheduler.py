"""Deterministic DST-aware scheduler for durable PostgreSQL-backed synchronization."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time
from typing import Protocol
from zoneinfo import ZoneInfo

from product_intelligence.domain.categories import PriceTaxBasis
from product_intelligence.domain.sync import (
    SyncDatasetKind,
    SyncDatasetState,
    SyncEnqueueOutcome,
    SyncStateRepository,
)
from product_intelligence.domain.sync_planning import (
    GSC_REPORTING_TIMEZONE,
    OPERATIONAL_SCHEDULE_TIMEZONE,
    SyncSchedulePolicy,
    compute_next_scheduled_at,
    plan_analytical_sync_windows,
    plan_woocommerce_acquisition,
)

# Priority tiers prevent historical catch-up/gap-recovery from starving current refreshes.
PRIORITY_TAX_RECONCILE = 30
PRIORITY_COMPLETE_CATALOGUE = 20
PRIORITY_CURRENT_REFRESH = 10
PRIORITY_CATCHUP_OR_GAP = 5


class SyncSchedulingMetadataLookup(Protocol):
    """Read-only port providing source tax basis and reporting timezones for scheduling."""

    async def get_source_price_tax_basis(self, source_code: str) -> PriceTaxBasis:
        """Return current durable price_tax_basis for a WooCommerce source."""
        ...

    async def get_reporting_timezone(
        self,
        *,
        dataset_kind: SyncDatasetKind,
        target_code: str,
    ) -> str:
        """Return authoritative reporting timezone (LA for GSC; stored TZ for GA4/Ads)."""
        ...


@dataclass(frozen=True, slots=True)
class SchedulerTickSummary:
    """Observable outcome of one deterministic scheduler evaluation tick."""

    evaluated_states: int
    skipped_disabled: int
    skipped_not_due: int
    skipped_dependency_chained: int
    enqueued_outcomes: tuple[SyncEnqueueOutcome, ...]


def _daily_complete_due(
    *,
    policy: SyncSchedulePolicy,
    last_complete_at: datetime | None,
    now_utc: datetime,
) -> bool:
    """Return True if today's Europe/Madrid daily complete reconciliation slot has passed."""
    if policy.daily_hour is None:
        return False
    tz = ZoneInfo(policy.schedule_timezone or OPERATIONAL_SCHEDULE_TIMEZONE)
    utc_now = now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
    local_now = utc_now.astimezone(tz)
    today_slot_local = datetime.combine(
        local_now.date(),
        time(hour=policy.daily_hour, minute=policy.daily_minute),
        tzinfo=tz,
    )
    if local_now < today_slot_local:
        return False
    if last_complete_at is None:
        return True
    last_utc = (
        last_complete_at.replace(tzinfo=UTC)
        if last_complete_at.tzinfo is None
        else last_complete_at.astimezone(UTC)
    )
    return last_utc < today_slot_local.astimezone(UTC)


class SyncSchedulerService:
    """Evaluates enabled SyncDatasetState policies and enqueues bounded due acquisitions.

    Key guarantees:
    - Disabled states (`enabled=False`) are never scheduled.
    - Missed timer ticks after outages collapse into ONE current acquisition / bounded plan
      rather than replaying a backlog of obsolete intervals.
    - `woocommerce_metadata` and `wpml_localization` run via explicit success-dependent
      chaining after complete catalogue reconciliation rather than blind timers.
    - Current rolling analytical refreshes receive higher priority than catch-up/gap chunks.
    """

    def __init__(
        self,
        *,
        sync_repository: SyncStateRepository,
        metadata_lookup: SyncSchedulingMetadataLookup,
    ) -> None:
        self._sync_repo = sync_repository
        self._metadata_lookup = metadata_lookup

    async def tick(self, *, now_utc: datetime | None = None) -> SchedulerTickSummary:
        """Evaluate all dataset states once and enqueue bounded due jobs."""
        now = (
            datetime.now(UTC)
            if now_utc is None
            else (
                now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
            )
        )
        states = await self._sync_repo.list_dataset_states()
        skipped_disabled = 0
        skipped_not_due = 0
        skipped_chained = 0
        outcomes: list[SyncEnqueueOutcome] = []

        for state in states:
            if not state.enabled:
                skipped_disabled += 1
                continue

            # Success-dependent datasets are triggered by worker chaining after complete
            # WooCommerce reconciliation rather than blind timers.
            if state.dataset_kind in ("woocommerce_metadata", "wpml_localization"):
                skipped_chained += 1
                continue

            policy = SyncSchedulePolicy.from_dict(state.schedule_policy)

            # Initialize next_scheduled_at on first tick after enabling without firing
            # spuriously unless already due (next_scheduled_at <= now).
            if state.next_scheduled_at is not None and state.next_scheduled_at > now:
                skipped_not_due += 1
                continue

            if state.dataset_kind == "woocommerce_products":
                enq = await self._schedule_woocommerce_products(state, policy=policy, now=now)
                outcomes.append(enq)
            elif state.dataset_kind in ("gsc", "ga4", "ads"):
                enqs = await self._schedule_analytical(state, policy=policy, now=now)
                outcomes.extend(enqs)

            # Always advance next_scheduled_at deterministically past `now` so missed
            # workstation/outage intervals never replay a backlog of obsolete timers.
            next_due = compute_next_scheduled_at(policy=policy, now_utc=now)
            await self._sync_repo.update_dataset_schedule(
                dataset_kind=state.dataset_kind,
                target_code=state.target_code,
                next_scheduled_at=next_due,
                now=now,
            )

        return SchedulerTickSummary(
            evaluated_states=len(states),
            skipped_disabled=skipped_disabled,
            skipped_not_due=skipped_not_due,
            skipped_dependency_chained=skipped_chained,
            enqueued_outcomes=tuple(outcomes),
        )

    async def _schedule_woocommerce_products(
        self,
        state: SyncDatasetState,
        *,
        policy: SyncSchedulePolicy,
        now: datetime,
    ) -> SyncEnqueueOutcome:
        tax_basis = await self._metadata_lookup.get_source_price_tax_basis(state.source_code)
        if tax_basis == "uncertain_pending_reconciliation":
            return await self._sync_repo.enqueue_job(
                dataset_kind="woocommerce_products",
                target_code=state.target_code,
                source_code=state.source_code,
                mode="tax_reconcile",
                params={"reason": "tax_basis_uncertain_pending_reconciliation"},
                trigger_kind="scheduled",
                priority=PRIORITY_TAX_RECONCILE,
                max_attempts=policy.max_attempts,
                available_at=now,
            )

        plan = plan_woocommerce_acquisition(
            watermark_at=state.watermark_at,
            policy=policy,
            now_utc=now,
        )
        if plan.mode == "complete" or _daily_complete_due(
            policy=policy,
            last_complete_at=state.last_complete_reconciliation_at,
            now_utc=now,
        ):
            return await self._sync_repo.enqueue_job(
                dataset_kind="woocommerce_products",
                target_code=state.target_code,
                source_code=state.source_code,
                mode="complete",
                params={"reason": "daily_or_initial_complete_reconciliation"},
                trigger_kind="scheduled",
                priority=PRIORITY_COMPLETE_CATALOGUE,
                max_attempts=policy.max_attempts,
                available_at=now,
            )

        # Resolve current watermark dynamically at execution time (do not freeze stale bounds).
        return await self._sync_repo.enqueue_job(
            dataset_kind="woocommerce_products",
            target_code=state.target_code,
            source_code=state.source_code,
            mode="incremental",
            params={"resolve_watermark_at_execution": True},
            trigger_kind="scheduled",
            priority=PRIORITY_CURRENT_REFRESH,
            max_attempts=policy.max_attempts,
            available_at=now,
        )

    async def _schedule_analytical(
        self,
        state: SyncDatasetState,
        *,
        policy: SyncSchedulePolicy,
        now: datetime,
    ) -> list[SyncEnqueueOutcome]:
        reporting_tz = (
            GSC_REPORTING_TIMEZONE
            if state.dataset_kind == "gsc"
            else await self._metadata_lookup.get_reporting_timezone(
                dataset_kind=state.dataset_kind,
                target_code=state.target_code,
            )
        )
        plan = plan_analytical_sync_windows(
            now_utc=now,
            reporting_timezone=reporting_tz,
            policy=policy,
            covered_intervals=state.derived_coverage_intervals,
            managed_history_start=state.managed_history_start_date,
        )
        results: list[SyncEnqueueOutcome] = []
        for acq in plan.planned_acquisitions:
            priority = (
                PRIORITY_CURRENT_REFRESH if acq.mode == "rolling" else PRIORITY_CATCHUP_OR_GAP
            )
            params: dict[str, object] = {
                "date_start": acq.window.start.isoformat(),
                "date_end": acq.window.end.isoformat(),
                "reason": acq.reason,
            }
            if state.dataset_kind == "ads":
                params["report_type"] = "all"
            outcome = await self._sync_repo.enqueue_job(
                dataset_kind=state.dataset_kind,
                target_code=state.target_code,
                source_code=state.source_code,
                mode=acq.mode,
                params=params,
                trigger_kind="scheduled",
                priority=priority,
                max_attempts=policy.max_attempts,
                available_at=now,
            )
            results.append(outcome)
        return results
