import { keepPreviousData, useQuery } from "@tanstack/react-query";
import {
  type CandidateStatus,
  fetchIngestionRuns,
  fetchIngestionSources,
  fetchMatchCandidatesPage,
  fetchReconciliationSummary,
} from "../api/observability";
import { pipQueryKeys } from "./queryKeys";
import { QUERY_POLICIES } from "./queryPolicies";

export function useIngestionSourcesQuery(enabled = true) {
  return useQuery({
    queryKey: pipQueryKeys.stewardship.sources(),
    queryFn: ({ signal }) => fetchIngestionSources(signal),
    enabled,
    staleTime: QUERY_POLICIES.contextMetadata.staleTime,
    gcTime: QUERY_POLICIES.contextMetadata.gcTime,
  });
}

export function useIngestionRunsQuery(limit = 25, enabled = true) {
  return useQuery({
    queryKey: pipQueryKeys.stewardship.runs(limit),
    queryFn: ({ signal }) => fetchIngestionRuns(limit, signal),
    enabled,
    staleTime: QUERY_POLICIES.stewardshipOps.staleTime,
    gcTime: QUERY_POLICIES.stewardshipOps.gcTime,
  });
}

export function useReconciliationSummaryQuery(enabled = true) {
  return useQuery({
    queryKey: pipQueryKeys.stewardship.reconciliationSummary(),
    queryFn: ({ signal }) => fetchReconciliationSummary(signal),
    enabled,
    staleTime: QUERY_POLICIES.stewardshipOps.staleTime,
    gcTime: QUERY_POLICIES.stewardshipOps.gcTime,
  });
}

export function useMatchCandidatesPageQuery(params: {
  status?: CandidateStatus | "";
  sourcePair?: string | null;
  ruleName?: string | null;
  minConfidence?: string | null;
  maxConfidence?: string | null;
  q?: string;
  limit: number;
  offset: number;
  enabled?: boolean;
}) {
  const scope = {
    status: params.status || "",
    sourcePair: params.sourcePair || "",
    ruleName: params.ruleName || "",
    minConfidence: params.minConfidence || "",
    maxConfidence: params.maxConfidence || "",
    q: params.q?.trim() || "",
    limit: params.limit,
    offset: params.offset,
  };
  return useQuery({
    queryKey: pipQueryKeys.stewardship.candidatesPage(scope),
    queryFn: ({ signal }) =>
      fetchMatchCandidatesPage({
        status: (scope.status as CandidateStatus | "") || undefined,
        sourcePair: scope.sourcePair || undefined,
        ruleName: scope.ruleName || undefined,
        minConfidence: scope.minConfidence || undefined,
        maxConfidence: scope.maxConfidence || undefined,
        q: scope.q || undefined,
        limit: scope.limit,
        offset: scope.offset,
        signal,
      }),
    enabled: params.enabled ?? true,
    staleTime: QUERY_POLICIES.stewardshipOps.staleTime,
    gcTime: QUERY_POLICIES.stewardshipOps.gcTime,
    placeholderData: keepPreviousData,
  });
}
