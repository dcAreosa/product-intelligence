import {
  type QueryClient,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import {
  type FetchSyncJobsParams,
  type SyncDatasetKind,
  type SyncOperationalStatusResponse,
  type SyncTriggerAllRequest,
  type SyncTriggerRequest,
  fetchSyncJobs,
  fetchSyncStatus,
  triggerDatasetSync,
  triggerStoreSyncAll,
} from "../api/sync";
import { pipQueryKeys } from "./queryKeys";

export const SYNC_POLL_INTERVALS_MS = {
  dataSourcesActive: 5_000,
  otherRouteActive: 15_000,
  dataSourcesIdle: 60_000,
  otherRouteIdle: 120_000,
  jobsHistoryActive: 10_000,
} as const;

export function computeSyncPollIntervalMs(options: {
  isDataSourcesRoute: boolean;
  hasActiveJobs: boolean;
  isDocumentVisible: boolean;
}): number | false {
  if (!options.isDocumentVisible) {
    return false;
  }
  if (options.hasActiveJobs) {
    return options.isDataSourcesRoute
      ? SYNC_POLL_INTERVALS_MS.dataSourcesActive
      : SYNC_POLL_INTERVALS_MS.otherRouteActive;
  }
  return options.isDataSourcesRoute
    ? SYNC_POLL_INTERVALS_MS.dataSourcesIdle
    : SYNC_POLL_INTERVALS_MS.otherRouteIdle;
}

function useDocumentVisible(): boolean {
  const [visible, setVisible] = useState<boolean>(() =>
    typeof document === "undefined"
      ? true
      : document.visibilityState !== "hidden",
  );

  useEffect(() => {
    if (typeof document === "undefined") return;
    const onVisibilityChange = () => {
      setVisible(document.visibilityState !== "hidden");
    };
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, []);

  return visible;
}

// Module-scoped baseline maps survive component remounts and store switches so
// acquisitions completing while the user is on another view/store are still detected.
const seenSuccessByDataset = new Map<string, string | null>();
const seenLifecycleByDataset = new Map<string, string>();

export function resetSyncInvalidationTracking(): void {
  seenSuccessByDataset.clear();
  seenLifecycleByDataset.clear();
}

function queryMatchesScope(
  queryKey: readonly unknown[],
  scope: { sourceCode?: string; targetCode?: string },
): boolean {
  const { sourceCode, targetCode } = scope;
  if (!sourceCode && !targetCode) return true;
  // Inspect structured scope objects inside queryKey when present; if a key has
  // no scope object (e.g. generic stewardship summary), allow invalidation.
  let foundScopeObject = false;
  for (const part of queryKey) {
    if (part && typeof part === "object" && !Array.isArray(part)) {
      const obj = part as Record<string, unknown>;
      if ("sourceCode" in obj && typeof obj.sourceCode === "string") {
        foundScopeObject = true;
        if (sourceCode && obj.sourceCode === sourceCode) return true;
      }
      if ("propertyCode" in obj && typeof obj.propertyCode === "string") {
        foundScopeObject = true;
        if (targetCode && obj.propertyCode === targetCode) return true;
      }
      if ("accountCode" in obj && typeof obj.accountCode === "string") {
        foundScopeObject = true;
        if (targetCode && obj.accountCode === targetCode) return true;
      }
    }
  }
  return !foundScopeObject;
}

/**
 * Targeted analytical cache invalidation invoked ONLY when a dataset's
 * durable `last_succeeded_at` timestamp advances. Scopes invalidation to the
 * affected store/property/account wherever the query-key encodes it, while
 * preserving URL state, Explorer filters, and Compare selections.
 */
export async function invalidateAnalyticalQueriesForDataset(
  queryClient: QueryClient,
  datasetKind: SyncDatasetKind,
  scope?: { sourceCode?: string; targetCode?: string },
): Promise<void> {
  const predicate = scope
    ? (query: { queryKey: readonly unknown[] }) =>
        queryMatchesScope(query.queryKey, scope)
    : undefined;

  const tasks: Promise<void>[] = [];
  if (datasetKind === "woocommerce_products") {
    tasks.push(
      queryClient.invalidateQueries({
        queryKey: pipQueryKeys.intelligence.all(),
        predicate,
      }),
      queryClient.invalidateQueries({
        queryKey: pipQueryKeys.catalog.all(),
        predicate,
      }),
      queryClient.invalidateQueries({
        queryKey: pipQueryKeys.stewardship.all(),
        predicate,
      }),
      queryClient.invalidateQueries({
        queryKey: pipQueryKeys.channels.all(),
        predicate,
      }),
    );
  } else if (datasetKind === "woocommerce_metadata") {
    tasks.push(
      queryClient.invalidateQueries({
        queryKey: pipQueryKeys.intelligence.all(),
        predicate,
      }),
      queryClient.invalidateQueries({
        queryKey: pipQueryKeys.stewardship.sources(),
      }),
    );
  } else if (datasetKind === "wpml_localization") {
    tasks.push(
      queryClient.invalidateQueries({
        queryKey: pipQueryKeys.intelligence.all(),
        predicate,
      }),
      queryClient.invalidateQueries({
        queryKey: ["pip", "channels", "gsc"],
        predicate,
      }),
      queryClient.invalidateQueries({
        queryKey: ["pip", "stewardship", "attribution-quality"],
        predicate,
      }),
    );
  } else if (datasetKind === "gsc") {
    tasks.push(
      queryClient.invalidateQueries({
        queryKey: ["pip", "channels", "gsc"],
        predicate,
      }),
      queryClient.invalidateQueries({
        queryKey: pipQueryKeys.intelligence.all(),
        predicate,
      }),
      queryClient.invalidateQueries({
        queryKey: ["pip", "stewardship", "attribution-quality"],
        predicate,
      }),
    );
  } else if (datasetKind === "ga4") {
    tasks.push(
      queryClient.invalidateQueries({
        queryKey: ["pip", "channels", "ga4"],
        predicate,
      }),
      queryClient.invalidateQueries({
        queryKey: pipQueryKeys.intelligence.all(),
        predicate,
      }),
      queryClient.invalidateQueries({
        queryKey: ["pip", "stewardship", "attribution-quality"],
        predicate,
      }),
    );
  } else if (datasetKind === "ads") {
    tasks.push(
      queryClient.invalidateQueries({
        queryKey: ["pip", "channels", "ads"],
        predicate,
      }),
      queryClient.invalidateQueries({
        queryKey: pipQueryKeys.intelligence.all(),
        predicate,
      }),
      queryClient.invalidateQueries({
        queryKey: ["pip", "stewardship", "attribution-quality"],
        predicate,
      }),
    );
  }
  await Promise.all(tasks);
}

/**
 * Single shared operational status polling owner, mounted once in PipAppShell.
 * All other consumers read the exact same query key without starting competing timers.
 */
export function useSyncStatusPollingOwner(options: {
  sourceCode?: string | null;
  isDataSourcesRoute: boolean;
  enabled?: boolean;
}) {
  const queryClient = useQueryClient();
  const isVisible = useDocumentVisible();
  const initializedRef = useRef<boolean>(false);

  const query = useQuery<SyncOperationalStatusResponse>({
    queryKey: pipQueryKeys.sync.status(options.sourceCode),
    queryFn: ({ signal }) => fetchSyncStatus(options.sourceCode, signal),
    enabled: options.enabled ?? true,
    staleTime: 10_000,
    gcTime: 10 * 60_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    refetchInterval: (q) => {
      const hasActive = (q.state.data?.active_job_count ?? 0) > 0;
      return computeSyncPollIntervalMs({
        isDataSourcesRoute: options.isDataSourcesRoute,
        hasActiveJobs: hasActive,
        isDocumentVisible: isVisible,
      });
    },
  });

  // Detect meaningful dataset transitions:
  // - Durable `last_succeeded_at` advance -> targeted analytical invalidation + history refresh.
  // - Job lifecycle change (attempt/failure/retry/running/queued change) -> history refresh ONLY
  //   (never invalidating analytical queries on failures, heartbeats, or merely queued/running jobs).
  useEffect(() => {
    const data = query.data;
    if (!data) return;

    const completedTargets: Array<{
      datasetKind: SyncDatasetKind;
      sourceCode: string;
      targetCode: string;
    }> = [];
    let historyChanged = false;

    for (const store of data.stores ?? []) {
      for (const ds of store.datasets ?? []) {
        const key = `${ds.dataset_kind}:${ds.target_code}`;
        const ts = ds.last_succeeded_at ?? null;
        const lifecycleFingerprint = [
          ds.last_attempted_at ?? "",
          ds.last_attempted_status ?? "",
          ds.consecutive_failures,
          ds.running_job?.job_id ?? "",
          ds.running_job?.attempt ?? "",
          ds.queued_job_count,
          ds.next_queued_job?.job_id ?? "",
        ].join("|");

        if (seenSuccessByDataset.has(key)) {
          const prevSuccess = seenSuccessByDataset.get(key) ?? null;
          if (ts !== null && ts !== prevSuccess) {
            completedTargets.push({
              datasetKind: ds.dataset_kind,
              sourceCode: ds.source_code,
              targetCode: ds.target_code,
            });
            historyChanged = true;
          }
        }
        seenSuccessByDataset.set(key, ts);

        if (seenLifecycleByDataset.has(key)) {
          const prevLifecycle = seenLifecycleByDataset.get(key);
          if (prevLifecycle !== lifecycleFingerprint) {
            historyChanged = true;
          }
        }
        seenLifecycleByDataset.set(key, lifecycleFingerprint);
      }
    }

    if (!initializedRef.current) {
      initializedRef.current = true;
    }

    const tasks: Promise<void>[] = [];
    for (const target of completedTargets) {
      tasks.push(
        invalidateAnalyticalQueriesForDataset(queryClient, target.datasetKind, {
          sourceCode: target.sourceCode,
          targetCode: target.targetCode,
        }),
      );
    }
    if (historyChanged) {
      tasks.push(
        queryClient.invalidateQueries({ queryKey: ["pip", "sync", "jobs"] }),
      );
    }
    if (tasks.length > 0) {
      void Promise.all(tasks);
    }
  }, [query.data, queryClient]);

  return query;
}

/**
 * Passive observer of the shared operational status query (zero competing polling loops).
 */
export function useSyncStatusQuery(sourceCode?: string | null, enabled = true) {
  return useQuery<SyncOperationalStatusResponse>({
    queryKey: pipQueryKeys.sync.status(sourceCode),
    queryFn: ({ signal }) => fetchSyncStatus(sourceCode, signal),
    enabled,
    staleTime: 10_000,
    gcTime: 10 * 60_000,
    refetchInterval: false,
    refetchOnWindowFocus: false,
  });
}

export function useSyncJobsQuery(
  params: FetchSyncJobsParams,
  options?: { enabled?: boolean; hasActiveJobs?: boolean },
) {
  const isVisible = useDocumentVisible();
  const page = params.page ?? 1;
  const pageSize = params.pageSize ?? 20;

  return useQuery({
    queryKey: pipQueryKeys.sync.jobs({
      sourceCode: params.sourceCode ?? null,
      datasetKind: params.datasetKind ?? null,
      status: params.status ?? null,
      page,
      pageSize,
    }),
    queryFn: ({ signal }) =>
      fetchSyncJobs({ ...params, page, pageSize }, signal),
    enabled: options?.enabled ?? true,
    staleTime: 10_000,
    gcTime: 10 * 60_000,
    placeholderData: (prev) => prev,
    refetchIntervalInBackground: false,
    refetchInterval:
      isVisible && (options?.hasActiveJobs ?? false)
        ? SYNC_POLL_INTERVALS_MS.jobsHistoryActive
        : false,
  });
}

export function useTriggerDatasetSyncMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: SyncTriggerRequest) => triggerDatasetSync(payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: pipQueryKeys.sync.all() });
    },
  });
}

export function useTriggerStoreSyncAllMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: SyncTriggerAllRequest) =>
      triggerStoreSyncAll(payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: pipQueryKeys.sync.all() });
    },
  });
}
