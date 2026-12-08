import {
  Alert,
  Badge,
  Button,
  Divider,
  Group,
  Modal,
  Paper,
  Stack,
  Text,
  Tooltip,
} from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import {
  AlertTriangle,
  BarChart3,
  Clock,
  Globe,
  History,
  Link2,
  Megaphone,
  Package,
  RefreshCw,
  Search,
  Tags,
} from "lucide-react";
import { useEffect, useState } from "react";
import type {
  SyncDatasetKind,
  SyncDatasetStatusResponse,
  SyncManualMode,
  SyncTriggerResponse,
} from "../../api/sync";
import { SemanticPill } from "../analytical/SemanticPill";
import {
  CONFIG_STATUS_META,
  EXECUTION_ACTIVITY_META,
  EXECUTION_HEALTH_META,
  JOB_MODE_LABELS,
  TRIGGER_OUTCOME_LABELS,
  computeElapsedSeconds,
  formatDurationSeconds,
  formatIntervals,
  formatSyncTimestamp,
  formatTaxBasisLabel,
} from "./syncFormatters";

export interface SyncDatasetCardProps {
  dataset: SyncDatasetStatusResponse;
  serverTime: string;
  canTriggerSync: boolean;
  isSubmitting: boolean;
  feedback?: SyncTriggerResponse | null;
  errorMessage?: string | null;
  onTrigger: (
    datasetKind: SyncDatasetKind,
    targetCode: string,
    mode: SyncManualMode,
  ) => void;
  onInspectHistory: (datasetKind: SyncDatasetKind) => void;
}

function DatasetIcon({ kind }: { kind: SyncDatasetKind }) {
  switch (kind) {
    case "woocommerce_products":
      return <Package size={16} aria-hidden="true" />;
    case "woocommerce_metadata":
      return <Tags size={16} aria-hidden="true" />;
    case "wpml_localization":
      return <Globe size={16} aria-hidden="true" />;
    case "gsc":
      return <Search size={16} aria-hidden="true" />;
    case "ga4":
      return <BarChart3 size={16} aria-hidden="true" />;
    case "ads":
      return <Megaphone size={16} aria-hidden="true" />;
  }
}

export function SyncDatasetCard({
  dataset,
  serverTime,
  canTriggerSync,
  isSubmitting,
  feedback,
  errorMessage,
  onTrigger,
  onInspectHistory,
}: SyncDatasetCardProps) {
  const [
    confirmCompleteOpen,
    { open: openConfirmComplete, close: closeConfirmComplete },
  ] = useDisclosure(false);

  // Live 1s elapsed tick ONLY while a job is actively running on this card.
  const [tickOffsetSec, setTickOffsetSec] = useState(0);
  const runningStartedAt = dataset.running_job?.started_at ?? null;
  useEffect(() => {
    setTickOffsetSec(0);
    if (!runningStartedAt) return;
    const timer = window.setInterval(() => {
      setTickOffsetSec((prev) => prev + 1);
    }, 1_000);
    return () => window.clearInterval(timer);
  }, [runningStartedAt, serverTime]);

  const baseElapsed = computeElapsedSeconds(
    dataset.running_job?.started_at,
    serverTime,
    dataset.running_job?.elapsed_seconds,
  );
  const liveElapsedSec =
    baseElapsed !== null ? baseElapsed + tickOffsetSec : null;

  const configMeta = CONFIG_STATUS_META[dataset.configuration_status];
  const activityMeta = EXECUTION_ACTIVITY_META[dataset.execution_activity];
  const healthMeta = EXECUTION_HEALTH_META[dataset.execution_health];
  const isWooProducts = dataset.dataset_kind === "woocommerce_products";
  const isChained = dataset.schedule_mode === "dependency_chained";
  const isAnalytical =
    dataset.dataset_kind === "gsc" ||
    dataset.dataset_kind === "ga4" ||
    dataset.dataset_kind === "ads";
  const supportsComplete = (dataset.supported_manual_modes ?? []).includes(
    "complete",
  );

  return (
    <>
      <Paper
        withBorder
        p="md"
        radius="md"
        data-testid={`sync-dataset-card-${dataset.dataset_kind}`}
      >
        <Stack gap="sm">
          {/* Header: Identity + independent Config / Activity / Health pills */}
          <Group
            justify="space-between"
            align="flex-start"
            gap="xs"
            wrap="wrap"
          >
            <Group gap="xs" align="center" wrap="nowrap">
              <DatasetIcon kind={dataset.dataset_kind} />
              <div>
                <Text fw={700} size="sm" lh={1.2}>
                  {dataset.display_label}
                </Text>
                <Text size="xs" c="dimmed">
                  {dataset.target_code}
                </Text>
              </div>
            </Group>
            <Group gap={4} wrap="wrap">
              <SemanticPill tone={healthMeta.tone}>
                {healthMeta.label}
              </SemanticPill>
              {dataset.execution_activity !== "idle" && (
                <SemanticPill tone={activityMeta.tone}>
                  {activityMeta.label}
                </SemanticPill>
              )}
              {dataset.configuration_status !== "configured" && (
                <SemanticPill tone={configMeta.tone}>
                  {configMeta.label}
                </SemanticPill>
              )}
            </Group>
          </Group>

          <Text size="xs" c="dimmed">
            {dataset.purpose}
          </Text>

          {/* Active execution state (running job + multiple queued jobs) */}
          {(dataset.running_job || dataset.queued_job_count > 0) && (
            <Paper
              withBorder
              p="xs"
              radius="sm"
              bg="var(--mantine-color-indigo-light)"
            >
              <Stack gap={4}>
                {dataset.running_job && (
                  <Group justify="space-between" gap="xs" wrap="wrap">
                    <Text size="xs" fw={600}>
                      Running #{dataset.running_job.job_id} (
                      {JOB_MODE_LABELS[dataset.running_job.mode]})
                      {dataset.running_job.attempt > 1
                        ? ` · Retry ${dataset.running_job.attempt}/${dataset.running_job.max_attempts}`
                        : ""}
                    </Text>
                    <Badge size="xs" variant="light" color="indigo">
                      Elapsed: {formatDurationSeconds(liveElapsedSec)}
                    </Badge>
                  </Group>
                )}
                {dataset.queued_job_count > 0 && (
                  <Text size="xs" c="dimmed">
                    {dataset.queued_job_count} queued job
                    {dataset.queued_job_count === 1 ? "" : "s"}
                    {dataset.next_queued_job
                      ? ` · Next: #${dataset.next_queued_job.job_id} (${JOB_MODE_LABELS[dataset.next_queued_job.mode]})`
                      : ""}
                  </Text>
                )}
              </Stack>
            </Paper>
          )}

          {/* Prior unresolved failure stays visible even while another job is queued/running */}
          {(dataset.last_error_summary || dataset.consecutive_failures > 0) && (
            <Alert
              color={dataset.execution_health === "failing" ? "red" : "yellow"}
              variant="light"
              p="xs"
              icon={<AlertTriangle size={14} />}
              title={`Last failure${dataset.consecutive_failures > 0 ? ` (${dataset.consecutive_failures} consecutive)` : ""}`}
            >
              <Text size="xs">
                {dataset.last_error_summary ??
                  dataset.last_error_code ??
                  "Synchronization failed."}
              </Text>
            </Alert>
          )}

          <Divider />

          {/* Dataset-family specific freshness & coverage */}
          <Stack gap={4}>
            {isWooProducts && (
              <>
                <Group justify="space-between" gap="xs">
                  <Text size="xs" c="dimmed">
                    Last incremental
                  </Text>
                  <Text size="xs" fw={500}>
                    {formatSyncTimestamp(dataset.last_incremental_succeeded_at)}
                  </Text>
                </Group>
                <Group justify="space-between" gap="xs">
                  <Text size="xs" c="dimmed">
                    Last complete reconciliation
                  </Text>
                  <Text size="xs" fw={500}>
                    {formatSyncTimestamp(
                      dataset.last_complete_reconciliation_at,
                    )}
                  </Text>
                </Group>
                <Group justify="space-between" gap="xs">
                  <Tooltip
                    label={
                      dataset.latest_product_observation_note ??
                      "Most recent individual product observation timestamp; not a global freshness guarantee."
                    }
                    multiline
                    maw={260}
                  >
                    <Text
                      size="xs"
                      c="dimmed"
                      style={{
                        textDecoration: "underline dotted",
                        cursor: "help",
                      }}
                    >
                      Latest product observation
                    </Text>
                  </Tooltip>
                  <Text size="xs" fw={500}>
                    {formatSyncTimestamp(dataset.latest_product_observed_at)}
                  </Text>
                </Group>
                {dataset.price_tax_basis && (
                  <Group justify="space-between" gap="xs">
                    <Text size="xs" c="dimmed">
                      Catalogue price tax basis
                    </Text>
                    <Badge
                      size="xs"
                      variant="light"
                      color={
                        dataset.price_tax_basis ===
                        "uncertain_pending_reconciliation"
                          ? "yellow"
                          : "gray"
                      }
                    >
                      {formatTaxBasisLabel(dataset.price_tax_basis)}
                    </Badge>
                  </Group>
                )}
              </>
            )}

            {isChained && (
              <>
                <Group justify="space-between" gap="xs">
                  <Text size="xs" c="dimmed">
                    Last successful sync
                  </Text>
                  <Text size="xs" fw={500}>
                    {formatSyncTimestamp(dataset.last_succeeded_at)}
                  </Text>
                </Group>
                {dataset.price_tax_basis && (
                  <Group justify="space-between" gap="xs">
                    <Text size="xs" c="dimmed">
                      Verified tax basis
                    </Text>
                    <Badge size="xs" variant="light" color="gray">
                      {formatTaxBasisLabel(dataset.price_tax_basis)}
                    </Badge>
                  </Group>
                )}
                <Group gap={6} align="flex-start" wrap="nowrap" mt={2}>
                  <Link2 size={13} style={{ marginTop: 2, flexShrink: 0 }} />
                  <Text size="xs" c="dimmed">
                    {dataset.dependency_note ??
                      "Dependency-driven: triggered automatically after complete WooCommerce reconciliation."}
                  </Text>
                </Group>
              </>
            )}

            {isAnalytical && (
              <>
                <Group justify="space-between" gap="xs">
                  <Text size="xs" c="dimmed">
                    Last successful sync
                  </Text>
                  <Text size="xs" fw={500}>
                    {formatSyncTimestamp(dataset.last_succeeded_at)}
                  </Text>
                </Group>
                <Group justify="space-between" gap="xs" wrap="wrap">
                  <Text size="xs" c="dimmed">
                    Acquired coverage
                  </Text>
                  <Text size="xs" fw={500}>
                    {formatIntervals(dataset.derived_coverage_intervals)}
                  </Text>
                </Group>
                <Group justify="space-between" gap="xs">
                  <Text size="xs" c="dimmed">
                    Latest observed fact date
                  </Text>
                  <Text size="xs" fw={500}>
                    {dataset.max_observed_fact_date ?? "—"}
                  </Text>
                </Group>
                {dataset.dataset_kind === "ads" &&
                  ((dataset.ads_campaign_coverage_intervals?.length ?? 0) > 0 ||
                    (dataset.ads_product_coverage_intervals?.length ?? 0) >
                      0) && (
                    <Text size="xs" c="dimmed">
                      Campaign:{" "}
                      {formatIntervals(dataset.ads_campaign_coverage_intervals)}{" "}
                      · Shopping:{" "}
                      {formatIntervals(dataset.ads_product_coverage_intervals)}
                    </Text>
                  )}
                {dataset.reporting_timezone && (
                  <Group justify="space-between" gap="xs">
                    <Text size="xs" c="dimmed">
                      Reporting timezone
                    </Text>
                    <Text size="xs">{dataset.reporting_timezone}</Text>
                  </Group>
                )}
                {dataset.coverage_note && (
                  <Text size="xs" c="dimmed" fs="italic">
                    {dataset.coverage_note}
                  </Text>
                )}
              </>
            )}
          </Stack>

          {/* Schedule information */}
          <Paper withBorder p="xs" radius="sm">
            <Stack gap={2}>
              <Group justify="space-between" gap="xs">
                <Group gap={4} wrap="nowrap">
                  <Clock size={12} aria-hidden="true" />
                  <Text size="xs" fw={600}>
                    Schedule
                  </Text>
                </Group>
                <SemanticPill
                  tone={dataset.schedule_enabled ? "ok" : "neutral"}
                >
                  {dataset.schedule_enabled ? "Enabled" : "Disabled"}
                </SemanticPill>
              </Group>
              <Text size="xs" c="dimmed">
                {dataset.schedule_summary}
              </Text>
              {isWooProducts && dataset.schedule_enabled && (
                <Text size="xs" c="dimmed">
                  Next incremental:{" "}
                  {formatSyncTimestamp(dataset.next_incremental_at)} · Next
                  complete:{" "}
                  {formatSyncTimestamp(dataset.next_complete_reconciliation_at)}
                </Text>
              )}
              {isAnalytical && dataset.schedule_enabled && (
                <Text size="xs" c="dimmed">
                  Next scheduled:{" "}
                  {formatSyncTimestamp(dataset.next_scheduled_at)}
                </Text>
              )}
            </Stack>
          </Paper>

          {/* Inline 202 Accepted / Error feedback */}
          {feedback && (
            <Alert color="indigo" variant="light" p="xs">
              <Text size="xs" fw={600}>
                {TRIGGER_OUTCOME_LABELS[feedback.outcome]}
                {feedback.job ? ` (#${feedback.job.job_id})` : ""}
                {!feedback.job && feedback.parent_job_id
                  ? ` (Parent #${feedback.parent_job_id})`
                  : ""}
              </Text>
              <Text size="xs" c="dimmed">
                {feedback.chained_note ?? feedback.execution_note}
              </Text>
            </Alert>
          )}
          {errorMessage && (
            <Alert color="red" variant="light" p="xs">
              <Text size="xs">{errorMessage}</Text>
            </Alert>
          )}

          {/* Actions */}
          <Group justify="space-between" gap="xs" wrap="wrap" mt="auto">
            <Group gap="xs" wrap="wrap">
              {canTriggerSync && (
                <Button
                  size="xs"
                  variant="light"
                  leftSection={<RefreshCw size={13} />}
                  loading={isSubmitting}
                  disabled={isSubmitting}
                  onClick={() =>
                    onTrigger(
                      dataset.dataset_kind,
                      dataset.target_code,
                      "default",
                    )
                  }
                  data-testid={`sync-now-${dataset.dataset_kind}`}
                >
                  Sync now
                </Button>
              )}
              {canTriggerSync && supportsComplete && (
                <Button
                  size="xs"
                  variant="subtle"
                  color="gray"
                  disabled={isSubmitting}
                  onClick={openConfirmComplete}
                  data-testid="sync-complete-woocommerce"
                >
                  Run complete reconciliation
                </Button>
              )}
            </Group>
            <Button
              size="xs"
              variant="subtle"
              leftSection={<History size={13} />}
              onClick={() => onInspectHistory(dataset.dataset_kind)}
            >
              History
            </Button>
          </Group>
        </Stack>
      </Paper>

      {supportsComplete && (
        <Modal
          opened={confirmCompleteOpen}
          onClose={closeConfirmComplete}
          title="Confirm complete WooCommerce reconciliation"
          centered
        >
          <Stack gap="sm">
            <Text size="sm">
              This enqueues a full catalogue scan for{" "}
              <strong>{dataset.target_code}</strong> to reconcile all products,
              stock, prices, and watermark state.
            </Text>
            <Text size="xs" c="dimmed">
              Any queued incremental job will be superseded. Upon successful
              completion, WooCommerce metadata and WPML localization will chain
              automatically.
            </Text>
            <Group justify="flex-end" mt="xs">
              <Button
                variant="default"
                size="xs"
                onClick={closeConfirmComplete}
              >
                Cancel
              </Button>
              <Button
                size="xs"
                loading={isSubmitting}
                onClick={() => {
                  onTrigger(
                    dataset.dataset_kind,
                    dataset.target_code,
                    "complete",
                  );
                  closeConfirmComplete();
                }}
                data-testid="confirm-complete-woocommerce-button"
              >
                Enqueue complete reconciliation
              </Button>
            </Group>
          </Stack>
        </Modal>
      )}
    </>
  );
}
