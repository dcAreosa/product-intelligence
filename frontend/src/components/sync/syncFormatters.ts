import type {
  SyncDatasetKind,
  SyncDatasetStatusResponse,
  SyncDateIntervalResponse,
  SyncJobItemResponse,
  SyncTriggerResponse,
  SyncWorkerRuntimeResponse,
} from "../../api/sync";
import type { SemanticTone } from "../../theme/pipTheme";

export const DATASET_KIND_LABELS: Record<SyncDatasetKind, string> = {
  woocommerce_products: "WooCommerce Catalogue",
  woocommerce_metadata: "WooCommerce Metadata",
  wpml_localization: "WPML Localization",
  gsc: "Google Search Console",
  ga4: "Google Analytics 4",
  ads: "Google Ads Shopping",
};

export const JOB_MODE_LABELS: Record<SyncJobItemResponse["mode"], string> = {
  incremental: "Incremental",
  complete: "Complete reconciliation",
  rolling: "Rolling refresh",
  backfill: "Historical backfill",
  gap_recovery: "Gap recovery",
  metadata: "Metadata verification",
  tax_reconcile: "Tax-basis reconciliation",
};

export const TRIGGER_KIND_LABELS: Record<
  SyncJobItemResponse["trigger_kind"],
  string
> = {
  scheduled: "Scheduled",
  manual: "Manual",
  chained: "Chained",
  cli: "CLI",
};

export const JOB_STATUS_META: Record<
  SyncJobItemResponse["status"],
  { label: string; tone: SemanticTone }
> = {
  queued: { label: "Queued", tone: "accent" },
  running: { label: "Running", tone: "accent" },
  succeeded: { label: "Succeeded", tone: "ok" },
  failed: { label: "Failed", tone: "danger" },
  cancelled: { label: "Superseded / Cancelled", tone: "neutral" },
  abandoned: { label: "Abandoned", tone: "danger" },
};

export const EXECUTION_HEALTH_META: Record<
  SyncDatasetStatusResponse["execution_health"],
  { label: string; tone: SemanticTone }
> = {
  healthy: { label: "Healthy", tone: "ok" },
  degraded: { label: "Degraded", tone: "warn" },
  failing: { label: "Failing", tone: "danger" },
  never_run: { label: "Not yet run", tone: "neutral" },
};

export const EXECUTION_ACTIVITY_META: Record<
  SyncDatasetStatusResponse["execution_activity"],
  { label: string; tone: SemanticTone }
> = {
  idle: { label: "Idle", tone: "neutral" },
  queued: { label: "Queued", tone: "accent" },
  running: { label: "Running", tone: "accent" },
};

export const CONFIG_STATUS_META: Record<
  SyncDatasetStatusResponse["configuration_status"],
  { label: string; tone: SemanticTone }
> = {
  configured: { label: "Configured", tone: "ok" },
  pending_initial_sync: { label: "Initial sync required", tone: "warn" },
  tax_reconciliation_required: {
    label: "Tax reconciliation required",
    tone: "warn",
  },
};

export const WORKER_STATUS_META: Record<
  SyncWorkerRuntimeResponse["status"],
  { label: string; detail: string; tone: SemanticTone }
> = {
  available_idle: {
    label: "Available (Idle)",
    detail:
      "Dedicated worker is online and ready for scheduled or manual jobs.",
    tone: "ok",
  },
  available_executing: {
    label: "Available (Executing)",
    detail: "Dedicated worker is actively executing a synchronization job.",
    tone: "accent",
  },
  stale: {
    label: "Unconfirmed / Stale",
    detail:
      "Worker heartbeat exceeded stale threshold. Existing stored data remains available, but new jobs will wait until a worker resumes.",
    tone: "warn",
  },
  gracefully_stopped: {
    label: "Gracefully Stopped",
    detail:
      "Worker was stopped cleanly. Stored analytical data remains readable; scheduled and manual jobs will wait until the worker starts.",
    tone: "warn",
  },
  no_evidence: {
    label: "No Worker Evidence",
    detail:
      "No worker runtime heartbeat has been recorded yet. Stored data remains readable.",
    tone: "neutral",
  },
};

export const TRIGGER_OUTCOME_LABELS: Record<
  SyncTriggerResponse["outcome"],
  string
> = {
  enqueued: "Queued for execution",
  deduplicated: "Reused existing active job",
  superseded_existing: "Superseded narrower queued job",
  coalesced: "Coalesced into queued window",
  satisfied_by_parent: "Satisfied via parent catalogue job",
  skipped: "Skipped",
};

export function formatSyncTimestamp(iso?: string | null): string {
  if (!iso) return "—";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return new Intl.DateTimeFormat("en-GB", {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(parsed);
}

export function formatDurationSeconds(raw?: number | string | null): string {
  if (raw === null || raw === undefined) return "—";
  const num = typeof raw === "number" ? raw : Number.parseFloat(raw);
  if (!Number.isFinite(num) || num < 0) return "—";
  if (num < 60) {
    return `${num.toFixed(num < 10 ? 1 : 0)}s`;
  }
  const mins = Math.floor(num / 60);
  const secs = Math.round(num % 60);
  return `${mins}m ${secs}s`;
}

export function computeElapsedSeconds(
  startedAt: string | null | undefined,
  serverTime: string | null | undefined,
  fallbackElapsed?: number | string | null,
): number | null {
  if (startedAt && serverTime) {
    const startMs = new Date(startedAt).getTime();
    const serverMs = new Date(serverTime).getTime();
    if (Number.isFinite(startMs) && Number.isFinite(serverMs)) {
      return Math.max(0, (serverMs - startMs) / 1000);
    }
  }
  if (fallbackElapsed !== null && fallbackElapsed !== undefined) {
    const n =
      typeof fallbackElapsed === "number"
        ? fallbackElapsed
        : Number.parseFloat(fallbackElapsed);
    if (Number.isFinite(n)) return Math.max(0, n);
  }
  return null;
}

export function formatIntervals(
  intervals?: SyncDateIntervalResponse[] | null,
): string {
  if (!intervals || intervals.length === 0) return "No acquired coverage";
  return intervals.map((iv) => `${iv.start} .. ${iv.end}`).join(", ");
}

export function formatCuratedSummary(job: SyncJobItemResponse): string {
  const s = job.summary;
  const parts: string[] = [];
  if (s.requested_date_start && s.requested_date_end) {
    parts.push(`${s.requested_date_start}..${s.requested_date_end}`);
  }
  if (s.report_type) {
    parts.push(`report=${s.report_type}`);
  }
  if (s.fetched_count !== null && s.fetched_count !== undefined) {
    parts.push(`${s.fetched_count.toLocaleString("en-US")} fetched`);
  } else if (s.imported_count !== null && s.imported_count !== undefined) {
    parts.push(`${s.imported_count.toLocaleString("en-US")} imported`);
  }
  if (
    s.created_count !== null &&
    s.created_count !== undefined &&
    s.created_count > 0
  ) {
    parts.push(`${s.created_count.toLocaleString("en-US")} new`);
  }
  if (
    s.updated_count !== null &&
    s.updated_count !== undefined &&
    s.updated_count > 0
  ) {
    parts.push(`${s.updated_count.toLocaleString("en-US")} updated`);
  }
  if (s.price_tax_basis) {
    parts.push(
      s.price_tax_basis === "tax_exclusive"
        ? "Excl. tax"
        : s.price_tax_basis === "tax_inclusive"
          ? "Incl. tax"
          : s.price_tax_basis,
    );
  }
  if (s.chained_job_ids && s.chained_job_ids.length > 0) {
    parts.push(`chained #${s.chained_job_ids.join(", #")}`);
  }
  return parts.length > 0 ? parts.join(" · ") : "Completed";
}

export function formatTaxBasisLabel(basis?: string | null): string {
  if (!basis || basis === "unspecified") return "Tax unspecified";
  if (basis === "tax_exclusive") return "Excl. tax";
  if (basis === "tax_inclusive") return "Incl. tax";
  if (basis === "uncertain_pending_reconciliation") return "Tax pending sync";
  return basis;
}
