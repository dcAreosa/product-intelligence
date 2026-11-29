import { apiGet } from "./client";
import type { components } from "./generated/schema";

export type IngestionStatus =
  components["schemas"]["IngestionRunResponse"]["status"];
export type CandidateStatus =
  components["schemas"]["MatchCandidateResponse"]["status"];
export type IngestionRunItem = components["schemas"]["IngestionRunResponse"];
export type SourceOverviewItem =
  components["schemas"]["SourceOverviewResponse"];
export type ReconciliationSummary =
  components["schemas"]["ReconciliationSummaryResponse"];
export type MatchCandidateItem =
  components["schemas"]["MatchCandidateResponse"];
export type MatchCandidatePage =
  components["schemas"]["MatchCandidatePageResponse"];

export interface MatchCandidatePageParams {
  status?: CandidateStatus | "";
  sourcePair?: string;
  leftSourceCode?: string;
  rightSourceCode?: string;
  ruleName?: string;
  minConfidence?: string;
  maxConfidence?: string;
  q?: string;
  limit?: number;
  offset?: number;
  signal?: AbortSignal;
}

export async function fetchIngestionRuns(
  limit = 25,
  signal?: AbortSignal,
): Promise<IngestionRunItem[]> {
  const qs = new URLSearchParams({ limit: String(limit) });
  const res = await apiGet<IngestionRunItem[]>(
    `/api/v1/ingestion/runs?${qs.toString()}`,
    { signal },
  );
  return res.data;
}

export async function fetchIngestionSources(
  signal?: AbortSignal,
): Promise<SourceOverviewItem[]> {
  const res = await apiGet<SourceOverviewItem[]>("/api/v1/ingestion/sources", {
    signal,
  });
  return res.data;
}

export async function fetchReconciliationSummary(
  signal?: AbortSignal,
): Promise<ReconciliationSummary> {
  const res = await apiGet<ReconciliationSummary>(
    "/api/v1/reconciliation/summary",
    { signal },
  );
  return res.data;
}

export async function fetchMatchCandidates(
  status: CandidateStatus | "" = "",
  limit = 50,
  signal?: AbortSignal,
): Promise<MatchCandidateItem[]> {
  const qs = new URLSearchParams({ limit: String(limit) });
  if (status) {
    qs.set("status", status);
  }
  const res = await apiGet<MatchCandidateItem[]>(
    `/api/v1/reconciliation/candidates?${qs.toString()}`,
    { signal },
  );
  return res.data;
}

export async function fetchMatchCandidatesPage(
  params: MatchCandidatePageParams,
): Promise<MatchCandidatePage> {
  const qs = new URLSearchParams({
    limit: String(params.limit ?? 25),
    offset: String(params.offset ?? 0),
  });
  if (params.status) qs.set("status", params.status);
  if (params.sourcePair) qs.set("source_pair", params.sourcePair);
  if (params.leftSourceCode) qs.set("left_source_code", params.leftSourceCode);
  if (params.rightSourceCode) {
    qs.set("right_source_code", params.rightSourceCode);
  }
  if (params.ruleName) qs.set("rule_name", params.ruleName);
  if (params.minConfidence) qs.set("min_confidence", params.minConfidence);
  if (params.maxConfidence) qs.set("max_confidence", params.maxConfidence);
  if (params.q && params.q.trim()) qs.set("q", params.q.trim());

  const res = await apiGet<MatchCandidatePage>(
    `/api/v1/reconciliation/candidates/page?${qs.toString()}`,
    { signal: params.signal },
  );
  return res.data;
}
