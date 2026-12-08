import {
  Alert,
  Button,
  Group,
  Modal,
  Paper,
  SimpleGrid,
  Stack,
  Text,
} from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import { RefreshCw } from "lucide-react";
import type { SyncOperationalStatusResponse } from "../../api/sync";
import { SemanticPill } from "../analytical/SemanticPill";
import { WORKER_STATUS_META, formatSyncTimestamp } from "./syncFormatters";

export interface SyncOverviewBarProps {
  status: SyncOperationalStatusResponse;
  activeStoreCode: string | null;
  activeStoreName: string | null;
  onTriggerSyncAll: (sourceCode: string) => void;
  isTriggeringAll: boolean;
}

export function SyncOverviewBar({
  status,
  activeStoreCode,
  activeStoreName,
  onTriggerSyncAll,
  isTriggeringAll,
}: SyncOverviewBarProps) {
  const [confirmOpen, { open: openConfirm, close: closeConfirm }] =
    useDisclosure(false);

  const enabledCount = (status.stores ?? []).reduce(
    (sum, store) =>
      sum + (store.datasets ?? []).filter((d) => d.schedule_enabled).length,
    0,
  );
  const workerMeta = WORKER_STATUS_META[status.worker_runtime.status];
  const datasetHealthTone =
    status.dataset_health_status === "attention_required"
      ? "danger"
      : status.dataset_health_status === "healthy"
        ? "ok"
        : "neutral";
  const datasetHealthLabel =
    status.dataset_health_status === "attention_required"
      ? `${status.attention_dataset_count} need attention`
      : status.dataset_health_status === "healthy"
        ? "All datasets healthy"
        : "No datasets";

  const canRunSyncAll = status.can_trigger_sync && Boolean(activeStoreCode);

  return (
    <>
      <Paper withBorder p="md" radius="md" data-testid="sync-overview-bar">
        <Stack gap="md">
          <Group
            justify="space-between"
            align="flex-start"
            wrap="wrap"
            gap="sm"
          >
            <div>
              <Group gap="xs" align="center" wrap="wrap">
                <Text fw={700} size="md">
                  Operational Overview
                </Text>
                <SemanticPill tone={datasetHealthTone}>
                  {datasetHealthLabel}
                </SemanticPill>
                <SemanticPill tone={workerMeta.tone}>
                  Worker: {workerMeta.label}
                </SemanticPill>
                {status.worker_runtime.scheduler_enabled !== null &&
                  status.worker_runtime.scheduler_enabled !== undefined && (
                    <SemanticPill
                      tone={
                        status.worker_runtime.scheduler_enabled
                          ? "ok"
                          : "neutral"
                      }
                    >
                      Scheduler:{" "}
                      {status.worker_runtime.scheduler_enabled
                        ? "Active"
                        : "Inactive"}
                    </SemanticPill>
                  )}
              </Group>
              <Text size="xs" c="dimmed" mt={4}>
                {workerMeta.detail}
                {status.worker_runtime.last_heartbeat_at
                  ? ` Last heartbeat: ${formatSyncTimestamp(status.worker_runtime.last_heartbeat_at)}`
                  : ""}
                {status.worker_runtime.app_revision
                  ? ` · ${status.worker_runtime.app_revision}`
                  : ""}
              </Text>
            </div>

            {canRunSyncAll && activeStoreCode && (
              <Button
                size="sm"
                leftSection={<RefreshCw size={15} />}
                loading={isTriggeringAll}
                disabled={isTriggeringAll}
                onClick={openConfirm}
                data-testid="sync-all-button"
              >
                Sync all{activeStoreName ? ` (${activeStoreName})` : ""}
              </Button>
            )}
          </Group>

          {status.overall_status === "worker_unavailable" && (
            <Alert
              color="yellow"
              variant="light"
              title="Background worker unavailable"
            >
              Existing stored analytical data remains readable, but automatic
              and manual synchronization jobs will remain queued until the
              dedicated worker process is running.
            </Alert>
          )}

          <SimpleGrid cols={{ base: 2, sm: 3, md: 5 }} spacing="sm">
            <Paper withBorder p="xs" radius="sm">
              <Text size="xs" c="dimmed">
                Configured datasets
              </Text>
              <Text size="lg" fw={700}>
                {status.configured_dataset_count}
              </Text>
            </Paper>
            <Paper withBorder p="xs" radius="sm">
              <Text size="xs" c="dimmed">
                Enabled schedules
              </Text>
              <Text size="lg" fw={700}>
                {enabledCount} / {status.configured_dataset_count}
              </Text>
            </Paper>
            <Paper withBorder p="xs" radius="sm">
              <Text size="xs" c="dimmed">
                Running jobs
              </Text>
              <Text size="lg" fw={700}>
                {status.running_job_count}
              </Text>
            </Paper>
            <Paper withBorder p="xs" radius="sm">
              <Text size="xs" c="dimmed">
                Queued jobs
              </Text>
              <Text size="lg" fw={700}>
                {status.queued_job_count}
              </Text>
            </Paper>
            <Paper withBorder p="xs" radius="sm">
              <Text size="xs" c="dimmed">
                Datasets needing attention
              </Text>
              <Text
                size="lg"
                fw={700}
                c={status.attention_dataset_count > 0 ? "red" : undefined}
              >
                {status.attention_dataset_count}
              </Text>
            </Paper>
          </SimpleGrid>
        </Stack>
      </Paper>

      <Modal
        opened={confirmOpen}
        onClose={closeConfirm}
        title={`Confirm store refresh (${activeStoreName ?? activeStoreCode ?? ""})`}
        centered
      >
        <Stack gap="sm">
          <Text size="sm">
            <strong>Sync all</strong> enqueues a coherent current-store refresh
            for asynchronous worker execution:
          </Text>
          <Text size="xs" c="dimmed" component="ul" pl="md" m={0}>
            <li>
              Complete WooCommerce catalogue reconciliation (including tax-basis
              handling).
            </li>
            <li>
              Success-dependent WooCommerce metadata and WPML localization
              chained automatically upon catalogue completion.
            </li>
            <li>
              Independent Google Search Console, GA4, and Google Ads rolling
              acquisitions with bounded applicable catch-up.
            </li>
          </Text>
          <Text size="xs" c="dimmed">
            This is <strong>not</strong> a full historical re-import. Existing
            queued or running jobs covering the same scope will be reused or
            superseded automatically.
          </Text>
          <Group justify="flex-end" mt="xs">
            <Button variant="default" size="xs" onClick={closeConfirm}>
              Cancel
            </Button>
            <Button
              size="xs"
              loading={isTriggeringAll}
              onClick={() => {
                if (activeStoreCode) {
                  onTriggerSyncAll(activeStoreCode);
                }
                closeConfirm();
              }}
              data-testid="confirm-sync-all-button"
            >
              Enqueue store refresh
            </Button>
          </Group>
        </Stack>
      </Modal>
    </>
  );
}
