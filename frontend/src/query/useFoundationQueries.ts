import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { fetchLiveness, fetchReadiness } from "../api/health";
import { fetchIntelligenceContext } from "../api/intelligence";
import { pipQueryKeys } from "./queryKeys";
import { QUERY_POLICIES } from "./queryPolicies";

export function useIntelligenceContextQuery(
  sourceCode?: string | null,
  options?: { enabled?: boolean },
) {
  return useQuery({
    queryKey: pipQueryKeys.intelligence.context(sourceCode),
    queryFn: ({ signal }) =>
      fetchIntelligenceContext(sourceCode ?? undefined, signal),
    enabled: options?.enabled ?? true,
    staleTime: QUERY_POLICIES.contextMetadata.staleTime,
    gcTime: QUERY_POLICIES.contextMetadata.gcTime,
  });
}

export function useHealthQueries() {
  const liveness = useQuery({
    queryKey: pipQueryKeys.health.live(),
    queryFn: ({ signal }) => fetchLiveness(signal),
    staleTime: QUERY_POLICIES.health.staleTime,
    gcTime: QUERY_POLICIES.health.gcTime,
  });

  const readiness = useQuery({
    queryKey: pipQueryKeys.health.ready(),
    queryFn: ({ signal }) => fetchReadiness(signal),
    staleTime: QUERY_POLICIES.health.staleTime,
    gcTime: QUERY_POLICIES.health.gcTime,
  });

  return { liveness, readiness };
}

/**
 * Triggers an explicit API refresh via TanStack Query invalidation.
 * Strictly re-queries the PIP API for latest stored database records;
 * does NOT trigger external WooCommerce, GSC, GA4, or Google Ads imports.
 */
export function useExplicitApiRefresh() {
  const queryClient = useQueryClient();
  return useCallback(async () => {
    await queryClient.invalidateQueries({ queryKey: pipQueryKeys.all });
  }, [queryClient]);
}
