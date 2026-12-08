import { describe, expect, it } from "vitest";
import { ApiError } from "../api/client";
import { translateApiError } from "../query/errorTranslation";
import { pipQueryKeys } from "../query/queryKeys";
import {
  QUERY_POLICIES,
  resolveAnalyticalWindowPolicy,
  shouldRetryQuery,
} from "../query/queryPolicies";
import { selectUnifiedProductsPlaceholderData } from "../query/useProductQueries";

describe("query configuration, scope keys & error translation", () => {
  it("isolates query keys by store, property, and reporting window", () => {
    const k1 = pipQueryKeys.intelligence.context("store_a");
    const k2 = pipQueryKeys.intelligence.context("store_b");
    expect(k1).not.toEqual(k2);

    const p1 = pipQueryKeys.intelligence.products({
      sourceCode: "store_a",
      dateFrom: "2026-10-01",
      dateTo: "2026-10-28",
      sortBy: "gsc_clicks",
      sortDir: "desc",
      page: 1,
      pageSize: 25,
    });
    const p2 = pipQueryKeys.intelligence.products({
      sourceCode: "store_a",
      dateFrom: "2026-10-01",
      dateTo: "2026-10-29",
      sortBy: "gsc_clicks",
      sortDir: "desc",
      page: 1,
      pageSize: 25,
    });
    expect(p1).not.toEqual(p2);
  });

  it("applies query-specific staleTime policies rather than one universal lifetime", () => {
    const ref = new Date(2026, 10, 27); // 2026-11-27
    const historical = resolveAnalyticalWindowPolicy("2026-11-10", ref);
    const recent = resolveAnalyticalWindowPolicy("2026-11-26", ref);

    expect(historical.tier).toBe("historical");
    expect(historical.staleTime).toBe(
      QUERY_POLICIES.historicalWindow.staleTime,
    );
    expect(recent.tier).toBe("recent");
    expect(recent.staleTime).toBe(QUERY_POLICIES.recentWindow.staleTime);
    expect(QUERY_POLICIES.contextMetadata.staleTime).toBeGreaterThan(
      QUERY_POLICIES.historicalWindow.staleTime,
    );
    expect(QUERY_POLICIES.stewardshipOps.staleTime).toBeLessThan(
      QUERY_POLICIES.recentWindow.staleTime,
    );
  });

  it("never retries 401/403/404/422 errors while retrying transient 503/504 up to 2 times", () => {
    expect(shouldRetryQuery(0, new ApiError("Unauth", 401))).toBe(false);
    expect(shouldRetryQuery(0, new ApiError("Forbidden", 403))).toBe(false);
    expect(shouldRetryQuery(0, new ApiError("Not found", 404))).toBe(false);
    expect(shouldRetryQuery(0, new ApiError("Invalid", 422))).toBe(false);

    expect(shouldRetryQuery(0, new ApiError("Timeout", 504))).toBe(true);
    expect(shouldRetryQuery(1, new ApiError("Unavailable", 503))).toBe(true);
    expect(shouldRetryQuery(2, new ApiError("Unavailable", 503))).toBe(false);
  });

  it("translates ApiError statuses and network TypeErrors cleanly", () => {
    const unauth = translateApiError(
      new ApiError("401", 401, {
        code: "authentication_required",
        detail: "Bearer token missing",
        requestId: "req-401",
      }),
    );
    expect(unauth).toMatchObject({
      kind: "unauthorized",
      requestId: "req-401",
      detail: "Bearer token missing",
      retryable: false,
    });

    const timeout = translateApiError(
      new ApiError("504", 504, {
        code: "query_timeout",
        requestId: "req-504",
      }),
    );
    expect(timeout.kind).toBe("timeout");
    expect(timeout.retryable).toBe(true);

    const net = translateApiError(new TypeError("Failed to fetch"));
    expect(net.kind).toBe("network");
    expect(net.retryable).toBe(true);
  });

  it("preserves unified product placeholderData only within matching store, properties, and date window", () => {
    const prevKey = pipQueryKeys.intelligence.products({
      sourceCode: "zoca_woocommerce",
      dateFrom: "2026-08-31",
      dateTo: "2026-11-28",
      ga4PropertyCode: "zoca-ga4",
      adsAccountCode: "zoca-ads",
      sortBy: "gsc_clicks",
      sortDir: "desc",
      page: 1,
      pageSize: 25,
    });
    const sentinel = { items: [{ id: 1 }] };

    // Same store, properties, and date window (sort/filter/page transition): allowed
    expect(
      selectUnifiedProductsPlaceholderData(sentinel, prevKey, {
        sourceCode: "zoca_woocommerce",
        dateFrom: "2026-08-31",
        dateTo: "2026-11-28",
        ga4PropertyCode: "zoca-ga4",
        adsAccountCode: "zoca-ads",
      }),
    ).toBe(sentinel);

    // Date-window change: must NOT reuse stale observations
    expect(
      selectUnifiedProductsPlaceholderData(sentinel, prevKey, {
        sourceCode: "zoca_woocommerce",
        dateFrom: "2026-11-01",
        dateTo: "2026-11-28",
        ga4PropertyCode: "zoca-ga4",
        adsAccountCode: "zoca-ads",
      }),
    ).toBeUndefined();

    // Store change: must NOT flash cross-store rows
    expect(
      selectUnifiedProductsPlaceholderData(sentinel, prevKey, {
        sourceCode: "digalco_woocommerce",
        dateFrom: "2026-08-31",
        dateTo: "2026-11-28",
        ga4PropertyCode: "zoca-ga4",
        adsAccountCode: "zoca-ads",
      }),
    ).toBeUndefined();

    // GA4 property or Ads account change: must NOT flash cross-property metrics
    expect(
      selectUnifiedProductsPlaceholderData(sentinel, prevKey, {
        sourceCode: "zoca_woocommerce",
        dateFrom: "2026-08-31",
        dateTo: "2026-11-28",
        ga4PropertyCode: "zoca-es",
        adsAccountCode: "zoca-ads",
      }),
    ).toBeUndefined();
    expect(
      selectUnifiedProductsPlaceholderData(sentinel, prevKey, {
        sourceCode: "zoca_woocommerce",
        dateFrom: "2026-08-31",
        dateTo: "2026-11-28",
        ga4PropertyCode: "zoca-ga4",
        adsAccountCode: null,
      }),
    ).toBeUndefined();
  });
});
