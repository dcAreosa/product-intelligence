import { apiGet, apiPost } from "./client";
import type { components } from "./generated/schema";

export type SyncOperationalStatusResponse =
  components["schemas"]["SyncOperationalStatusResponse"];
export type SyncStoreGroupResponse =
  components["schemas"]["SyncStoreGroupResponse"];
export type SyncDatasetStatusResponse =
  components["schemas"]["SyncDatasetStatusResponse"];
export type SyncWorkerRuntimeResponse =
  components["schemas"]["SyncWorkerRuntimeResponse"];
export type SyncJobHistoryPageResponse =
  components["schemas"]["SyncJobHistoryPageResponse"];
export type SyncJobItemResponse = components["schemas"]["SyncJobItemResponse"];
export type SyncTriggerRequest = components["schemas"]["SyncTriggerRequest"];
export type SyncTriggerResponse = components["schemas"]["SyncTriggerResponse"];
export type SyncTriggerAllRequest =
  components["schemas"]["SyncTriggerAllRequest"];
export type SyncTriggerAllResponse =
  components["schemas"]["SyncTriggerAllResponse"];
export type SyncDateIntervalResponse =
  components["schemas"]["SyncDateIntervalResponse"];

export type SyncDatasetKind = SyncDatasetStatusResponse["dataset_kind"];
export type SyncJobStatus = SyncJobItemResponse["status"];
export type SyncManualMode = NonNullable<SyncTriggerRequest["mode"]>;

const SYNC_TRIGGER_HEADERS: Record<string, string> = {
  "X-PIP-Sync-Request": "1",
};

export async function fetchSyncStatus(
  sourceCode?: string | null,
  signal?: AbortSignal,
): Promise<SyncOperationalStatusResponse> {
  const qs = new URLSearchParams();
  if (sourceCode) {
    qs.set("source_code", sourceCode);
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  const { data } = await apiGet<SyncOperationalStatusResponse>(
    `/api/v1/sync/status${suffix}`,
    { signal },
  );
  return data;
}

export interface FetchSyncJobsParams {
  sourceCode?: string | null;
  datasetKind?: SyncDatasetKind | null;
  status?: SyncJobStatus | null;
  page?: number;
  pageSize?: number;
}

export async function fetchSyncJobs(
  params: FetchSyncJobsParams,
  signal?: AbortSignal,
): Promise<SyncJobHistoryPageResponse> {
  const qs = new URLSearchParams();
  if (params.sourceCode) qs.set("source_code", params.sourceCode);
  if (params.datasetKind) qs.set("dataset_kind", params.datasetKind);
  if (params.status) qs.set("status", params.status);
  qs.set("page", String(params.page ?? 1));
  qs.set("page_size", String(params.pageSize ?? 20));
  const { data } = await apiGet<SyncJobHistoryPageResponse>(
    `/api/v1/sync/jobs?${qs.toString()}`,
    { signal },
  );
  return data;
}

export async function triggerDatasetSync(
  payload: SyncTriggerRequest,
): Promise<SyncTriggerResponse> {
  const { data } = await apiPost<SyncTriggerResponse, SyncTriggerRequest>(
    "/api/v1/sync/trigger",
    payload,
    { headers: SYNC_TRIGGER_HEADERS, acceptStatuses: [202] },
  );
  return data;
}

export async function triggerStoreSyncAll(
  payload: SyncTriggerAllRequest,
): Promise<SyncTriggerAllResponse> {
  const { data } = await apiPost<SyncTriggerAllResponse, SyncTriggerAllRequest>(
    "/api/v1/sync/trigger-all",
    payload,
    { headers: SYNC_TRIGGER_HEADERS, acceptStatuses: [202] },
  );
  return data;
}
