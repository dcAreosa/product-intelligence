import { keepPreviousData, useQuery } from "@tanstack/react-query";
import {
  type CandidateStatus,
  type DecisionType,
  fetchAttributionQualityDiagnostics,
  fetchIngestionRuns,
  fetchIngestionSources,
  fetchIntraStoreIdentityDiagnostics,
  fetchMatchCandidatesPage,
  fetchReconciliationDecisionsPage,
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

export function useReconciliationDecisionsPageQuery(params: {
  decision?: DecisionType | "";
  sourceCode?: string | null;
  limit: number;
  offset: number;
  enabled?: boolean;
}) {
  const scope = {
    decision: params.decision || "",
    sourceCode: params.sourceCode || "",
    limit: params.limit,
    offset: params.offset,
  };
  return useQuery({
    queryKey: pipQueryKeys.stewardship.decisionsPage(scope),
    queryFn: ({ signal }) =>
      fetchReconciliationDecisionsPage({
        decision: (scope.decision as DecisionType | "") || undefined,
        sourceCode: scope.sourceCode || undefined,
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

export function useIntraStoreIdentityDiagnosticsQuery(params: {
  sourceCode: string | null;
  identifierKind?: "all" | "sku" | "dcatalogo_id";
  dateFrom?: string | null;
  dateTo?: string | null;
  ga4Property?: string | null;
  adsAccount?: string | null;
  limit?: number;
  offset?: number;
  enabled?: boolean;
}) {
  const scope = {
    sourceCode: params.sourceCode ?? "",
    identifierKind: params.identifierKind ?? "all",
    dateFrom: params.dateFrom ?? "",
    dateTo: params.dateTo ?? "",
    ga4Property: params.ga4Property ?? "",
    adsAccount: params.adsAccount ?? "",
    limit: params.limit ?? 50,
    offset: params.offset ?? 0,
  };
  return useQuery({
    queryKey: pipQueryKeys.stewardship.intraStoreIssues(scope),
    queryFn: ({ signal }) =>
      fetchIntraStoreIdentityDiagnostics({
        sourceCode: scope.sourceCode,
        identifierKind: scope.identifierKind,
        dateFrom: scope.dateFrom || null,
        dateTo: scope.dateTo || null,
        ga4Property: scope.ga4Property || null,
        adsAccount: scope.adsAccount || null,
        limit: scope.limit,
        offset: scope.offset,
        signal,
      }),
    enabled: (params.enabled ?? true) && Boolean(params.sourceCode),
    staleTime: QUERY_POLICIES.stewardshipOps.staleTime,
    gcTime: QUERY_POLICIES.stewardshipOps.gcTime,
    placeholderData: keepPreviousData,
  });
}

export function useAttributionQualityDiagnosticsQuery(params: {
  sourceCode: string | null;
  dateFrom: string;
  dateTo: string;
  gscProperty?: string | null;
  ga4Property?: string | null;
  adsAccount?: string | null;
  limit?: number;
  enabled?: boolean;
}) {
  const scope = {
    sourceCode: params.sourceCode ?? "",
    dateFrom: params.dateFrom,
    dateTo: params.dateTo,
    gscProperty: params.gscProperty ?? "",
    ga4Property: params.ga4Property ?? "",
    adsAccount: params.adsAccount ?? "",
    limit: params.limit ?? 50,
  };
  return useQuery({
    queryKey: pipQueryKeys.stewardship.attributionQuality(scope),
    queryFn: ({ signal }) =>
      fetchAttributionQualityDiagnostics({
        sourceCode: scope.sourceCode,
        dateFrom: scope.dateFrom,
        dateTo: scope.dateTo,
        gscProperty: scope.gscProperty || null,
        ga4Property: scope.ga4Property || null,
        adsAccount: scope.adsAccount || null,
        limit: scope.limit,
        signal,
      }),
    enabled:
      (params.enabled ?? true) &&
      Boolean(params.sourceCode) &&
      Boolean(params.dateFrom) &&
      Boolean(params.dateTo),
    staleTime: QUERY_POLICIES.stewardshipOps.staleTime,
    gcTime: QUERY_POLICIES.stewardshipOps.gcTime,
    placeholderData: keepPreviousData,
  });
}
