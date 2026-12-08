import {
  Alert,
  Badge,
  Button,
  Divider,
  Drawer,
  Group,
  Pagination,
  Paper,
  Select,
  Stack,
  Table,
  Text,
} from "@mantine/core";
import { Info } from "lucide-react";
import { useState } from "react";
import type {
  SyncDatasetKind,
  SyncJobHistoryPageResponse,
  SyncJobItemResponse,
  SyncJobStatus,
} from "../../api/sync";
import { AnalyticalState } from "../analytical/AnalyticalState";
import { SemanticPill } from "../analytical/SemanticPill";
import {
  DATASET_KIND_LABELS,
  JOB_MODE_LABELS,
  JOB_STATUS_META,
  TRIGGER_KIND_LABELS,
  formatCuratedSummary,
  formatDurationSeconds,
  formatSyncTimestamp,
} from "./syncFormatters";

export interface SyncJobHistorySectionProps {
  data: SyncJobHistoryPageResponse | undefined;
  isLoading: boolean;
  isError: boolean;
  errorMessage?: string | null;
  datasetFilter: SyncDatasetKind | null;
  statusFilter: SyncJobStatus | null;
  page: number;
  pageSize: number;
  onChangeDataset: (kind: SyncDatasetKind | null) => void;
  onChangeStatus: (status: SyncJobStatus | null) => void;
  onChangePage: (page: number) => void;
  onRetry: () => void;
}

const DATASET_FILTER_OPTIONS = [
  { value: "", label: "All datasets" },
  { value: "woocommerce_products", label: "WooCommerce Catalogue" },
  { value: "woocommerce_metadata", label: "WooCommerce Metadata" },
  { value: "wpml_localization", label: "WPML Localization" },
  { value: "gsc", label: "Google Search Console" },
  { value: "ga4", label: "Google Analytics 4" },
  { value: "ads", label: "Google Ads Shopping" },
];

const STATUS_FILTER_OPTIONS = [
  { value: "", label: "All statuses" },
  { value: "running", label: "Running" },
  { value: "queued", label: "Queued" },
  { value: "succeeded", label: "Succeeded" },
  { value: "failed", label: "Failed" },
  { value: "cancelled", label: "Superseded / Cancelled" },
  { value: "abandoned", label: "Abandoned" },
];

export function SyncJobHistorySection({
  data,
  isLoading,
  isError,
  errorMessage,
  datasetFilter,
  statusFilter,
  page,
  pageSize,
  onChangeDataset,
  onChangeStatus,
  onChangePage,
  onRetry,
}: SyncJobHistorySectionProps) {
  const [selectedJob, setSelectedJob] = useState<SyncJobItemResponse | null>(
    null,
  );
  const totalPages = Math.max(1, Math.ceil((data?.total ?? 0) / pageSize));

  return (
    <>
      <Paper withBorder p="md" radius="md" data-testid="sync-job-history">
        <Stack gap="md">
          <Group justify="space-between" align="flex-end" wrap="wrap" gap="sm">
            <div>
              <Text fw={700} size="md">
                Execution History
              </Text>
              <Text size="xs" c="dimmed">
                Server-paginated synchronization log with curated summaries and
                sanitized diagnostics ({data?.total ?? 0} total jobs).
              </Text>
            </div>
            <Group gap="xs" wrap="wrap">
              <Select
                aria-label="Filter history by dataset"
                size="xs"
                w={190}
                value={datasetFilter ?? ""}
                onChange={(val) =>
                  onChangeDataset((val || null) as SyncDatasetKind | null)
                }
                data={DATASET_FILTER_OPTIONS}
              />
              <Select
                aria-label="Filter history by status"
                size="xs"
                w={165}
                value={statusFilter ?? ""}
                onChange={(val) =>
                  onChangeStatus((val || null) as SyncJobStatus | null)
                }
                data={STATUS_FILTER_OPTIONS}
              />
            </Group>
          </Group>

          {isLoading && !data ? (
            <AnalyticalState
              kind="loading"
              title="Loading execution history"
              description="Fetching paginated synchronization job records."
            />
          ) : isError ? (
            <AnalyticalState
              kind="error"
              title="Unable to load execution history"
              description={
                errorMessage ?? "The synchronization history endpoint failed."
              }
              actionLabel="Retry"
              onAction={onRetry}
            />
          ) : !data || (data.items ?? []).length === 0 ? (
            <AnalyticalState
              kind="empty"
              title="No matching synchronization jobs"
              description="Adjust the dataset or status filters to inspect other executions."
            />
          ) : (
            <>
              {/* Desktop compact table */}
              <Table.ScrollContainer minWidth={720} visibleFrom="sm">
                <Table striped highlightOnHover verticalSpacing="xs" fz="xs">
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Job</Table.Th>
                      <Table.Th>Dataset</Table.Th>
                      <Table.Th>Mode &amp; Trigger</Table.Th>
                      <Table.Th>Status</Table.Th>
                      <Table.Th>Started</Table.Th>
                      <Table.Th>Duration</Table.Th>
                      <Table.Th>Summary</Table.Th>
                      <Table.Th />
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {(data.items ?? []).map((job) => {
                      const statusMeta = JOB_STATUS_META[job.status];
                      return (
                        <Table.Tr key={job.job_id}>
                          <Table.Td fw={600}>#{job.job_id}</Table.Td>
                          <Table.Td>
                            <Text size="xs" fw={600}>
                              {DATASET_KIND_LABELS[job.dataset_kind]}
                            </Text>
                            <Text size="xs" c="dimmed">
                              {job.target_code}
                            </Text>
                          </Table.Td>
                          <Table.Td>
                            <Text size="xs">{JOB_MODE_LABELS[job.mode]}</Text>
                            <Text size="xs" c="dimmed">
                              {TRIGGER_KIND_LABELS[job.trigger_kind]} · Attempt{" "}
                              {job.attempt}/{job.max_attempts}
                            </Text>
                          </Table.Td>
                          <Table.Td>
                            <SemanticPill tone={statusMeta.tone}>
                              {statusMeta.label}
                            </SemanticPill>
                          </Table.Td>
                          <Table.Td>
                            {formatSyncTimestamp(
                              job.started_at ?? job.created_at,
                            )}
                          </Table.Td>
                          <Table.Td>
                            {formatDurationSeconds(
                              job.duration_seconds ?? job.elapsed_seconds,
                            )}
                          </Table.Td>
                          <Table.Td maw={260}>
                            <Text size="xs" lineClamp={2}>
                              {job.error_summary ?? formatCuratedSummary(job)}
                            </Text>
                          </Table.Td>
                          <Table.Td>
                            <Button
                              size="compact-xs"
                              variant="subtle"
                              leftSection={<Info size={12} />}
                              onClick={() => setSelectedJob(job)}
                            >
                              Details
                            </Button>
                          </Table.Td>
                        </Table.Tr>
                      );
                    })}
                  </Table.Tbody>
                </Table>
              </Table.ScrollContainer>

              {/* Mobile stacked cards (zero horizontal page overflow) */}
              <Stack gap="xs" hiddenFrom="sm">
                {(data.items ?? []).map((job) => {
                  const statusMeta = JOB_STATUS_META[job.status];
                  return (
                    <Paper key={job.job_id} withBorder p="xs" radius="sm">
                      <Stack gap={4}>
                        <Group justify="space-between" gap="xs">
                          <Text size="xs" fw={700}>
                            #{job.job_id} ·{" "}
                            {DATASET_KIND_LABELS[job.dataset_kind]}
                          </Text>
                          <SemanticPill tone={statusMeta.tone}>
                            {statusMeta.label}
                          </SemanticPill>
                        </Group>
                        <Text size="xs" c="dimmed">
                          {JOB_MODE_LABELS[job.mode]} ·{" "}
                          {TRIGGER_KIND_LABELS[job.trigger_kind]} ·{" "}
                          {formatDurationSeconds(
                            job.duration_seconds ?? job.elapsed_seconds,
                          )}
                        </Text>
                        <Text size="xs" lineClamp={2}>
                          {job.error_summary ?? formatCuratedSummary(job)}
                        </Text>
                        <Group justify="space-between" align="center">
                          <Text size="xs" c="dimmed">
                            {formatSyncTimestamp(
                              job.started_at ?? job.created_at,
                            )}
                          </Text>
                          <Button
                            size="compact-xs"
                            variant="subtle"
                            onClick={() => setSelectedJob(job)}
                          >
                            Details
                          </Button>
                        </Group>
                      </Stack>
                    </Paper>
                  );
                })}
              </Stack>

              {totalPages > 1 && (
                <Group justify="space-between" align="center" wrap="wrap">
                  <Text size="xs" c="dimmed">
                    Page {page} of {totalPages}
                  </Text>
                  <Pagination
                    size="xs"
                    total={totalPages}
                    value={page}
                    onChange={onChangePage}
                    getControlProps={(control) => {
                      if (control === "previous") {
                        return { "aria-label": "Previous history page" };
                      }
                      if (control === "next") {
                        return { "aria-label": "Next history page" };
                      }
                      if (control === "first") {
                        return { "aria-label": "First history page" };
                      }
                      if (control === "last") {
                        return { "aria-label": "Last history page" };
                      }
                      return {};
                    }}
                  />
                </Group>
              )}
            </>
          )}
        </Stack>
      </Paper>

      <Drawer
        opened={selectedJob !== null}
        onClose={() => setSelectedJob(null)}
        title={
          selectedJob
            ? `Job #${selectedJob.job_id} · ${DATASET_KIND_LABELS[selectedJob.dataset_kind]}`
            : "Job details"
        }
        position="right"
        size="md"
      >
        {selectedJob && (
          <Stack gap="sm">
            <Group gap="xs" wrap="wrap">
              <SemanticPill tone={JOB_STATUS_META[selectedJob.status].tone}>
                {JOB_STATUS_META[selectedJob.status].label}
              </SemanticPill>
              <Badge variant="light" color="gray">
                {JOB_MODE_LABELS[selectedJob.mode]}
              </Badge>
              <Badge variant="light" color="gray">
                {TRIGGER_KIND_LABELS[selectedJob.trigger_kind]}
              </Badge>
            </Group>

            {selectedJob.error_summary && (
              <Alert
                color="red"
                variant="light"
                title={selectedJob.error_code ?? "Failure detail"}
              >
                <Text size="xs">{selectedJob.error_summary}</Text>
              </Alert>
            )}

            <Divider />

            <Stack gap={4}>
              <Group justify="space-between">
                <Text size="xs" c="dimmed">
                  Target
                </Text>
                <Text size="xs" fw={500}>
                  {selectedJob.target_code}
                </Text>
              </Group>
              <Group justify="space-between">
                <Text size="xs" c="dimmed">
                  Store
                </Text>
                <Text size="xs" fw={500}>
                  {selectedJob.source_code}
                </Text>
              </Group>
              <Group justify="space-between">
                <Text size="xs" c="dimmed">
                  Attempts
                </Text>
                <Text size="xs" fw={500}>
                  {selectedJob.attempt} / {selectedJob.max_attempts}
                </Text>
              </Group>
              <Group justify="space-between">
                <Text size="xs" c="dimmed">
                  Created
                </Text>
                <Text size="xs">
                  {formatSyncTimestamp(selectedJob.created_at)}
                </Text>
              </Group>
              <Group justify="space-between">
                <Text size="xs" c="dimmed">
                  Started
                </Text>
                <Text size="xs">
                  {formatSyncTimestamp(selectedJob.started_at)}
                </Text>
              </Group>
              <Group justify="space-between">
                <Text size="xs" c="dimmed">
                  Finished
                </Text>
                <Text size="xs">
                  {formatSyncTimestamp(selectedJob.finished_at)}
                </Text>
              </Group>
              <Group justify="space-between">
                <Text size="xs" c="dimmed">
                  Duration
                </Text>
                <Text size="xs" fw={500}>
                  {formatDurationSeconds(
                    selectedJob.duration_seconds ?? selectedJob.elapsed_seconds,
                  )}
                </Text>
              </Group>
              {selectedJob.triggered_by_principal_id && (
                <Group justify="space-between">
                  <Text size="xs" c="dimmed">
                    Triggered by
                  </Text>
                  <Text size="xs">{selectedJob.triggered_by_principal_id}</Text>
                </Group>
              )}
              {selectedJob.correlation_id && (
                <Group justify="space-between">
                  <Text size="xs" c="dimmed">
                    Correlation ID
                  </Text>
                  <Text size="xs" ff="monospace">
                    {selectedJob.correlation_id}
                  </Text>
                </Group>
              )}
            </Stack>

            <Divider />

            <Text size="xs" fw={700}>
              Curated Execution Summary
            </Text>
            <Text size="xs">{formatCuratedSummary(selectedJob)}</Text>

            {(selectedJob.native_run_refs ?? []).length > 0 && (
              <>
                <Divider />
                <Text size="xs" fw={700}>
                  Native Run References
                </Text>
                <Stack gap={4}>
                  {(selectedJob.native_run_refs ?? []).map((ref) => (
                    <Badge
                      key={`${ref.table}-${ref.run_id}-${ref.report_type ?? ""}`}
                      variant="outline"
                      color="gray"
                      size="sm"
                    >
                      {ref.table} #{ref.run_id}
                      {ref.report_type ? ` (${ref.report_type})` : ""}
                    </Badge>
                  ))}
                </Stack>
              </>
            )}
          </Stack>
        )}
      </Drawer>
    </>
  );
}
