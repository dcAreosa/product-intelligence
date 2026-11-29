import { QueryClient } from "@tanstack/react-query";
import { ApiError } from "../api/client";
import { computeInclusiveDays, formatLocalIsoDate } from "../routing/urlState";

const MINUTE_MS = 60_000;

/**
 * Query-specific staleness policies per Phase 8B specification (SD-07 revision).
 * Explicitly avoids a single universal 2–5 min cache lifetime across all query classes.
 */
export const QUERY_POLICIES = {
  /** Store/property/account metadata from /intelligence/context and /ingestion/sources */
  contextMetadata: {
    staleTime: 15 * MINUTE_MS,
    gcTime: 60 * MINUTE_MS,
  },
  /** Analytical observations for historical windows (date_to strictly before today - 2d) */
  historicalWindow: {
    staleTime: 10 * MINUTE_MS,
    gcTime: 30 * MINUTE_MS,
  },
  /** Analytical observations touching the most recent 2 calendar days */
  recentWindow: {
    staleTime: 3 * MINUTE_MS,
    gcTime: 15 * MINUTE_MS,
  },
  /** Operational ingestion runs and reconciliation candidates */
  stewardshipOps: {
    staleTime: 1 * MINUTE_MS,
    gcTime: 10 * MINUTE_MS,
  },
  /** Lightweight liveness/readiness probes */
  health: {
    staleTime: 30_000,
    gcTime: 5 * MINUTE_MS,
  },
} as const;

export function resolveAnalyticalWindowPolicy(
  dateTo: string,
  referenceDate = new Date(),
): { staleTime: number; gcTime: number; tier: "historical" | "recent" } {
  const todayIso = formatLocalIsoDate(referenceDate);
  const daysFromToday = computeInclusiveDays(dateTo, todayIso) - 1;
  if (Number.isFinite(daysFromToday) && daysFromToday > 2) {
    return {
      ...QUERY_POLICIES.historicalWindow,
      tier: "historical",
    };
  }
  return {
    ...QUERY_POLICIES.recentWindow,
    tier: "recent",
  };
}

export function shouldRetryQuery(
  failureCount: number,
  error: unknown,
): boolean {
  if (failureCount >= 2) return false;
  if (error instanceof ApiError) {
    // Never retry client validation, authentication, authorization, or missing resource errors
    if (
      error.status === 400 ||
      error.status === 401 ||
      error.status === 403 ||
      error.status === 404 ||
      error.status === 422
    ) {
      return false;
    }
  }
  return true;
}

export function createPipQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        refetchOnWindowFocus: false,
        refetchOnReconnect: true,
        retry: shouldRetryQuery,
        staleTime: QUERY_POLICIES.recentWindow.staleTime,
        gcTime: QUERY_POLICIES.recentWindow.gcTime,
      },
    },
  });
}
