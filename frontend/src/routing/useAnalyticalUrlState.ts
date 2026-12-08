import { useCallback, useLayoutEffect, useMemo, useRef } from "react";
import { useLocation, useSearchParams } from "react-router";
import {
  type AnalyticalUrlState,
  MAX_COMPARISON_WINDOW_DAYS,
  MAX_GENERAL_WINDOW_DAYS,
  type ParsedUrlStateResult,
  applyAnalyticalStateInvariants,
  buildSharedContextSearch,
  parseAnalyticalSearchParams,
  serializeAnalyticalSearchParams,
} from "./urlState";

export interface ReturnOriginState {
  returnTo?: string;
  returnLabel?: string;
}

export type AnalyticalUrlStatePatch =
  | Partial<AnalyticalUrlState>
  | ((current: AnalyticalUrlState) => Partial<AnalyticalUrlState>);

export interface UseAnalyticalUrlStateOptions {
  defaultDateWindow?: { dateFrom: string; dateTo: string } | null;
}

export function useAnalyticalUrlState(
  options?: UseAnalyticalUrlStateOptions,
): ParsedUrlStateResult & {
  rawSearch: string;
  maxWindowDays: number;
  updateUrlState: (
    patch: AnalyticalUrlStatePatch,
    options?: { replace?: boolean },
  ) => void;
  buildHref: (pathname: string, extra?: Partial<AnalyticalUrlState>) => string;
  returnOrigin: ReturnOriginState;
} {
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const rawSearch = searchParams.toString();
  const defaultDateFrom = options?.defaultDateWindow?.dateFrom ?? null;
  const defaultDateTo = options?.defaultDateWindow?.dateTo ?? null;
  const defaultDateWindow = useMemo(
    () =>
      defaultDateFrom && defaultDateTo
        ? { dateFrom: defaultDateFrom, dateTo: defaultDateTo }
        : null,
    [defaultDateFrom, defaultDateTo],
  );

  const maxWindowDays = location.pathname.startsWith("/compare")
    ? MAX_COMPARISON_WINDOW_DAYS
    : MAX_GENERAL_WINDOW_DAYS;

  const parsed = useMemo(
    () =>
      parseAnalyticalSearchParams(searchParams, {
        maxWindowDays,
        defaultDateWindow,
      }),
    [searchParams, maxWindowDays, defaultDateWindow],
  );

  // Keep synchronous refs for the latest committed searchParams and any queued
  // updates not yet committed by React Router v7's startTransition navigation.
  // Clearing pending state in useLayoutEffect (post-commit) prevents an in-flight
  // event handler from ever reading stale searchParams between render and commit.
  const latestSearchParamsRef = useRef<URLSearchParams>(searchParams);
  const latestLocationStateRef = useRef<unknown>(location.state);
  const latestMaxWindowRef = useRef<number>(maxWindowDays);
  const latestDefaultWindowRef = useRef<{
    dateFrom: string;
    dateTo: string;
  } | null>(defaultDateWindow);
  const committedRawRef = useRef<string>(rawSearch);
  const pendingParamsRef = useRef<URLSearchParams | null>(null);
  const pendingQueueRef = useRef<Set<string>>(new Set());

  latestSearchParamsRef.current = searchParams;
  latestLocationStateRef.current = location.state;
  latestMaxWindowRef.current = maxWindowDays;
  latestDefaultWindowRef.current = defaultDateWindow;

  useLayoutEffect(() => {
    if (committedRawRef.current !== rawSearch) {
      committedRawRef.current = rawSearch;
      if (
        pendingParamsRef.current &&
        rawSearch === pendingParamsRef.current.toString()
      ) {
        pendingParamsRef.current = null;
        pendingQueueRef.current.clear();
      } else if (!pendingQueueRef.current.has(rawSearch)) {
        // External navigation (Link, Back/Forward, route transition) supersedes pending queue
        pendingParamsRef.current = null;
        pendingQueueRef.current.clear();
      }
    }
  }, [rawSearch]);

  const updateUrlState = useCallback(
    (patch: AnalyticalUrlStatePatch, options?: { replace?: boolean }) => {
      const baseParams =
        pendingParamsRef.current ?? latestSearchParamsRef.current;
      const current = parseAnalyticalSearchParams(baseParams, {
        maxWindowDays: latestMaxWindowRef.current,
        defaultDateWindow: latestDefaultWindowRef.current,
      }).state;
      const resolvedPatch =
        typeof patch === "function" ? patch(current) : patch;
      const next = applyAnalyticalStateInvariants(current, resolvedPatch);
      const nextParams = serializeAnalyticalSearchParams(next);
      const nextRaw = nextParams.toString();
      if (nextRaw === baseParams.toString()) {
        return;
      }
      pendingParamsRef.current = nextParams;
      pendingQueueRef.current.add(nextRaw);
      setSearchParams(nextParams, {
        replace: options?.replace ?? false,
        state: latestLocationStateRef.current,
      });
    },
    [setSearchParams],
  );

  const buildHref = useCallback(
    (pathname: string, extra?: Partial<AnalyticalUrlState>) => {
      return `${pathname}${buildSharedContextSearch(parsed.state, extra)}`;
    },
    [parsed.state],
  );

  const returnOrigin = useMemo<ReturnOriginState>(() => {
    const raw = location.state as ReturnOriginState | null;
    if (raw && typeof raw === "object") {
      return {
        returnTo: typeof raw.returnTo === "string" ? raw.returnTo : undefined,
        returnLabel:
          typeof raw.returnLabel === "string" ? raw.returnLabel : undefined,
      };
    }
    return {};
  }, [location.state]);

  return {
    ...parsed,
    rawSearch,
    maxWindowDays,
    updateUrlState,
    buildHref,
    returnOrigin,
  };
}
