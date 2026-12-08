import { Alert, Group, SimpleGrid, Stack, Text, Title } from "@mantine/core";
import { useState } from "react";
import { useOutletContext } from "react-router";
import type {
  SyncDatasetKind,
  SyncJobStatus,
  SyncManualMode,
  SyncTriggerAllResponse,
  SyncTriggerResponse,
} from "../api/sync";
import { AnalyticalState } from "../components/analytical/AnalyticalState";
import type { PipShellOutletContext } from "../components/layout/PipAppShell";
import { SyncDatasetCard } from "../components/sync/SyncDatasetCard";
import { SyncJobHistorySection } from "../components/sync/SyncJobHistorySection";
import { SyncOverviewBar } from "../components/sync/SyncOverviewBar";
import {
  DATASET_KIND_LABELS,
  TRIGGER_OUTCOME_LABELS,
} from "../components/sync/syncFormatters";
import { translateApiError } from "../query/errorTranslation";
import {
  useSyncJobsQuery,
  useSyncStatusQuery,
  useTriggerDatasetSyncMutation,
  useTriggerStoreSyncAllMutation,
} from "../query/useSyncQueries";

const CATALOGUE_KINDS: ReadonlySet<SyncDatasetKind> = new Set([
  "woocommerce_products",
  "woocommerce_metadata",
  "wpml_localization",
]);

const ANALYTICAL_KINDS: ReadonlySet<SyncDatasetKind> = new Set([
  "gsc",
  "ga4",
  "ads",
]);

export function DataSourcesPage() {
  const { capabilities } = useOutletContext<PipShellOutletContext>();
  const activeStoreCode = capabilities.selectedSource?.code ?? null;
  const activeStoreName = capabilities.selectedSource?.name ?? null;

  const [datasetFilter, setDatasetFilter] = useState<SyncDatasetKind | null>(
    null,
  );
  const [statusFilter, setStatusFilter] = useState<SyncJobStatus | null>(null);
  const [page, setPage] = useState(1);
  const pageSize = 20;

  const [submittingKey, setSubmittingKey] = useState<string | null>(null);
  const [datasetFeedback, setDatasetFeedback] = useState<
    Record<string, SyncTriggerResponse>
  >({});
  const [datasetErrors, setDatasetErrors] = useState<Record<string, string>>(
    {},
  );
  const [syncAllFeedback, setSyncAllFeedback] =
    useState<SyncTriggerAllResponse | null>(null);
  const [syncAllError, setSyncAllError] = useState<string | null>(null);

  // Passive observer of the shared polling owner mounted in PipAppShell.
  const statusQuery = useSyncStatusQuery(activeStoreCode, true);
  const hasActiveJobs = (statusQuery.data?.active_job_count ?? 0) > 0;

  const jobsQuery = useSyncJobsQuery(
    {
      sourceCode: activeStoreCode,
      datasetKind: datasetFilter,
      status: statusFilter,
      page,
      pageSize,
    },
    { enabled: true, hasActiveJobs },
  );

  const triggerOne = useTriggerDatasetSyncMutation();
  const triggerAll = useTriggerStoreSyncAllMutation();

  const handleTriggerDataset = (
    datasetKind: SyncDatasetKind,
    targetCode: string,
    mode: SyncManualMode,
  ) => {
    const key = `${datasetKind}:${targetCode}`;
    if (submittingKey === key) return;
    setSubmittingKey(key);
    setDatasetErrors((prev) =>
      Object.fromEntries(Object.entries(prev).filter(([k]) => k !== key)),
    );

    triggerOne.mutate(
      { dataset_kind: datasetKind, target_code: targetCode, mode },
      {
        onSuccess: (res) => {
          setDatasetFeedback((prev) => ({ ...prev, [key]: res }));
        },
        onError: (err) => {
          const translated = translateApiError(err);
          setDatasetErrors((prev) => ({
            ...prev,
            [key]: translated.detail || translated.title,
          }));
        },
        onSettled: () => {
          setSubmittingKey(null);
        },
      },
    );
  };

  const handleTriggerSyncAll = (sourceCode: string) => {
    setSyncAllError(null);
    triggerAll.mutate(
      { source_code: sourceCode },
      {
        onSuccess: (res) => {
          setSyncAllFeedback(res);
          const nextMap: Record<string, SyncTriggerResponse> = {};
          for (const item of res.items ?? []) {
            nextMap[`${item.dataset_kind}:${item.target_code}`] = item;
          }
          setDatasetFeedback((prev) => ({ ...prev, ...nextMap }));
        },
        onError: (err) => {
          const translated = translateApiError(err);
          setSyncAllError(translated.detail || translated.title);
        },
      },
    );
  };

  const statusError = statusQuery.isError
    ? translateApiError(statusQuery.error)
    : null;
  const jobsError = jobsQuery.isError
    ? translateApiError(jobsQuery.error)
    : null;

  const stores = statusQuery.data?.stores ?? [];

  return (
    <Stack gap="md" data-testid="data-sources-page">
      <div>
        <Title order={2} size="h3">
          Data Sources
        </Title>
        <Text size="sm" c="dimmed">
          Operational synchronization health, schedules, worker availability,
          manual refresh controls, and execution history.
        </Text>
      </div>

      {statusQuery.isPending && !statusQuery.data ? (
        <AnalyticalState
          kind="loading"
          title="Loading Data Sources"
          description="Fetching operational synchronization states and worker runtime evidence."
        />
      ) : statusError && !statusQuery.data ? (
        <AnalyticalState
          kind="error"
          title="Synchronization status unavailable"
          description={statusError.detail || statusError.title}
          error={statusError}
          actionLabel="Retry"
          onAction={() => void statusQuery.refetch()}
        />
      ) : !statusQuery.data || stores.length === 0 ? (
        <AnalyticalState
          kind="empty"
          title="No configured synchronization datasets"
          description="Your current principal scope does not have any bootstrapped synchronization datasets."
        />
      ) : (
        <>
          {statusError && (
            <Alert color="yellow" variant="light" title="Showing cached status">
              Latest status refresh failed (
              {statusError.detail || statusError.title}). Displaying previously
              fetched synchronization state.
            </Alert>
          )}

          <SyncOverviewBar
            status={statusQuery.data}
            activeStoreCode={activeStoreCode ?? stores[0]?.source_code ?? null}
            activeStoreName={activeStoreName ?? stores[0]?.source_name ?? null}
            onTriggerSyncAll={handleTriggerSyncAll}
            isTriggeringAll={triggerAll.isPending}
          />

          {syncAllFeedback && (
            <Alert
              color="indigo"
              variant="light"
              withCloseButton
              onClose={() => setSyncAllFeedback(null)}
              title={`Store refresh accepted (${syncAllFeedback.source_code})`}
              data-testid="sync-all-feedback"
            >
              <Stack gap={4}>
                <Text size="xs">{syncAllFeedback.execution_note}</Text>
                <Text size="xs" c="dimmed">
                  Enqueued: {syncAllFeedback.enqueued_count} · Reused:{" "}
                  {syncAllFeedback.reused_count} · Superseded:{" "}
                  {syncAllFeedback.superseded_count} · Satisfied via parent:{" "}
                  {syncAllFeedback.satisfied_by_parent_count} · Correlation:{" "}
                  {syncAllFeedback.correlation_id}
                </Text>
                <Group gap="xs" wrap="wrap">
                  {(syncAllFeedback.items ?? []).map((it) => (
                    <Text
                      key={`${it.dataset_kind}:${it.target_code}`}
                      size="xs"
                    >
                      <strong>{DATASET_KIND_LABELS[it.dataset_kind]}:</strong>{" "}
                      {TRIGGER_OUTCOME_LABELS[it.outcome]}
                      {it.job
                        ? ` (#${it.job.job_id})`
                        : it.parent_job_id
                          ? ` (Parent #${it.parent_job_id})`
                          : ""}
                    </Text>
                  ))}
                </Group>
              </Stack>
            </Alert>
          )}

          {syncAllError && (
            <Alert
              color="red"
              variant="light"
              withCloseButton
              onClose={() => setSyncAllError(null)}
              title="Store refresh rejected"
            >
              <Text size="xs">{syncAllError}</Text>
            </Alert>
          )}

          {stores.map((store) => {
            const storeDatasets = store.datasets ?? [];
            const catalogueDatasets = storeDatasets.filter((d) =>
              CATALOGUE_KINDS.has(d.dataset_kind),
            );
            const analyticalDatasets = storeDatasets.filter((d) =>
              ANALYTICAL_KINDS.has(d.dataset_kind),
            );
            return (
              <Stack key={store.source_code} gap="md">
                {catalogueDatasets.length > 0 && (
                  <Stack gap="xs">
                    <Text fw={700} size="sm">
                      {store.source_name} — Catalogue &amp; Localization
                    </Text>
                    <SimpleGrid cols={{ base: 1, md: 2, lg: 3 }} spacing="md">
                      {catalogueDatasets.map((ds) => {
                        const key = `${ds.dataset_kind}:${ds.target_code}`;
                        return (
                          <SyncDatasetCard
                            key={key}
                            dataset={ds}
                            serverTime={statusQuery.data.server_time}
                            canTriggerSync={statusQuery.data.can_trigger_sync}
                            isSubmitting={submittingKey === key}
                            feedback={datasetFeedback[key] ?? null}
                            errorMessage={datasetErrors[key] ?? null}
                            onTrigger={handleTriggerDataset}
                            onInspectHistory={(kind) => {
                              setDatasetFilter(kind);
                              setPage(1);
                            }}
                          />
                        );
                      })}
                    </SimpleGrid>
                  </Stack>
                )}

                {analyticalDatasets.length > 0 && (
                  <Stack gap="xs">
                    <Text fw={700} size="sm">
                      {store.source_name} — Analytical Channels
                    </Text>
                    <SimpleGrid cols={{ base: 1, md: 2, lg: 3 }} spacing="md">
                      {analyticalDatasets.map((ds) => {
                        const key = `${ds.dataset_kind}:${ds.target_code}`;
                        return (
                          <SyncDatasetCard
                            key={key}
                            dataset={ds}
                            serverTime={statusQuery.data.server_time}
                            canTriggerSync={statusQuery.data.can_trigger_sync}
                            isSubmitting={submittingKey === key}
                            feedback={datasetFeedback[key] ?? null}
                            errorMessage={datasetErrors[key] ?? null}
                            onTrigger={handleTriggerDataset}
                            onInspectHistory={(kind) => {
                              setDatasetFilter(kind);
                              setPage(1);
                            }}
                          />
                        );
                      })}
                    </SimpleGrid>
                  </Stack>
                )}
              </Stack>
            );
          })}

          <SyncJobHistorySection
            data={jobsQuery.data}
            isLoading={jobsQuery.isPending}
            isError={jobsQuery.isError}
            errorMessage={jobsError?.detail ?? jobsError?.title ?? null}
            datasetFilter={datasetFilter}
            statusFilter={statusFilter}
            page={page}
            pageSize={pageSize}
            onChangeDataset={(kind) => {
              setDatasetFilter(kind);
              setPage(1);
            }}
            onChangeStatus={(st) => {
              setStatusFilter(st);
              setPage(1);
            }}
            onChangePage={setPage}
            onRetry={() => void jobsQuery.refetch()}
          />
        </>
      )}
    </Stack>
  );
}
