import type {
  CoverageDateInterval,
  IntelligencePropertyOption,
} from "../api/intelligence";
import {
  DEFAULT_WINDOW_DAYS,
  computeInclusiveDays,
  formatLocalIsoDate,
  isValidIsoDate,
} from "../routing/urlState";
import type { ChannelCapabilityBindings } from "./capabilities";

export type AnalyticalChannelKey = "gsc" | "ga4" | "ads";

const CHANNEL_LABELS: Record<AnalyticalChannelKey, string> = {
  gsc: "GSC",
  ga4: "GA4",
  ads: "Ads",
};

/**
 * Threshold in calendar days beyond which a configured source's processed
 * coverage end is surfaced as potentially stale (tolerates normal GSC
 * America/Los_Angeles 3-4 day lag relative to Europe/Madrid without false positives).
 */
export const STALE_LAG_THRESHOLD_DAYS = 5;

export interface ResolvedSourceCoverage {
  channel: AnalyticalChannelKey;
  label: string;
  propertyCode: string;
  intervals: CoverageDateInterval[];
  coverageStartDate: string | null;
  coverageEndDate: string | null;
  maxObservedFactDate: string | null;
  lastSucceededImportAt: string | null;
  reportingTimezone: string | null;
}

export interface StoreCoverageWindowSummary {
  sources: ResolvedSourceCoverage[];
  coveredSources: ResolvedSourceCoverage[];
  commonIntervals: CoverageDateInterval[];
  commonStartDate: string | null;
  commonEndDate: string | null;
  defaultWindow: { dateFrom: string; dateTo: string } | null;
}

export interface SourceWindowCoverageCheck {
  channel: AnalyticalChannelKey;
  label: string;
  propertyCode: string;
  coverageStartDate: string | null;
  coverageEndDate: string | null;
  maxObservedFactDate: string | null;
  lastSucceededImportAt: string | null;
  requestedDays: number;
  coveredDays: number;
  uncoveredDays: number;
  hasAnyCoverage: boolean;
  isPartiallyCovered: boolean;
  isStale: boolean;
}

export interface ProcessedWindowCoverageEvaluation {
  requestedFrom: string;
  requestedTo: string;
  requestedDays: number;
  perSource: SourceWindowCoverageCheck[];
  hasPartialCoverage: boolean;
  hasStaleSources: boolean;
  partialSourceLabels: string[];
  staleSourceLabels: string[];
  badgeLabel: string | null;
  summaryText: string;
}

/** Pure UTC calendar date shift on YYYY-MM-DD (immune to browser DST/TZ drift). */
export function shiftIsoDate(isoDate: string, deltaDays: number): string {
  const parts = isoDate.split("-").map(Number);
  const year = parts[0] ?? 1970;
  const month = parts[1] ?? 1;
  const day = parts[2] ?? 1;
  const ms = Date.UTC(year, month - 1, day) + deltaDays * 86_400_000;
  const shifted = new Date(ms);
  const y = shifted.getUTCFullYear();
  const m = String(shifted.getUTCMonth() + 1).padStart(2, "0");
  const d = String(shifted.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

/** Build an inclusive YYYY-MM-DD window of `days` ending on `endDate`. */
export function buildWindowEndingOn(
  endDate: string,
  days = DEFAULT_WINDOW_DAYS,
): { dateFrom: string; dateTo: string } {
  const safeDays = Math.max(1, Math.floor(days));
  return {
    dateFrom: shiftIsoDate(endDate, -(safeDays - 1)),
    dateTo: endDate,
  };
}

function normalizeIntervals(
  prop: IntelligencePropertyOption,
): CoverageDateInterval[] {
  const raw: CoverageDateInterval[] =
    prop.coverage_intervals && prop.coverage_intervals.length > 0
      ? prop.coverage_intervals
      : prop.coverage_start_date && prop.coverage_end_date
        ? [{ start: prop.coverage_start_date, end: prop.coverage_end_date }]
        : [];

  const valid = raw
    .filter(
      (iv) =>
        isValidIsoDate(iv.start) &&
        isValidIsoDate(iv.end) &&
        iv.start <= iv.end,
    )
    .sort((a, b) =>
      a.start !== b.start
        ? a.start.localeCompare(b.start)
        : a.end.localeCompare(b.end),
    );

  const merged: CoverageDateInterval[] = [];
  for (const iv of valid) {
    const prev = merged[merged.length - 1];
    if (!prev) {
      merged.push({ ...iv });
      continue;
    }
    const nextAfterPrev = shiftIsoDate(prev.end, 1);
    if (iv.start <= nextAfterPrev) {
      if (iv.end > prev.end) {
        prev.end = iv.end;
      }
    } else {
      merged.push({ ...iv });
    }
  }
  return merged;
}

/** Exact inclusive intersection of two sorted, merged YYYY-MM-DD interval lists. */
export function intersectCoverageIntervals(
  left: readonly CoverageDateInterval[],
  right: readonly CoverageDateInterval[],
): CoverageDateInterval[] {
  const out: CoverageDateInterval[] = [];
  let i = 0;
  let j = 0;
  while (i < left.length && j < right.length) {
    const a = left[i];
    const b = right[j];
    if (!a || !b) break;
    const start = a.start > b.start ? a.start : b.start;
    const end = a.end < b.end ? a.end : b.end;
    if (start <= end) {
      out.push({ start, end });
    }
    if (a.end < b.end) {
      i += 1;
    } else {
      j += 1;
    }
  }
  return out;
}

/** Count inclusive days within [dateFrom, dateTo] covered by merged intervals. */
export function countCoveredDaysInWindow(
  intervals: readonly CoverageDateInterval[],
  dateFrom: string,
  dateTo: string,
): number {
  if (
    !isValidIsoDate(dateFrom) ||
    !isValidIsoDate(dateTo) ||
    dateFrom > dateTo
  ) {
    return 0;
  }
  const overlap = intersectCoverageIntervals(intervals, [
    { start: dateFrom, end: dateTo },
  ]);
  let total = 0;
  for (const iv of overlap) {
    const days = computeInclusiveDays(iv.start, iv.end);
    if (Number.isFinite(days) && days > 0) {
      total += days;
    }
  }
  return total;
}

function resolveActiveProperty(
  options: readonly IntelligencePropertyOption[],
  defaultProp: IntelligencePropertyOption | null,
  overrideCode: string | null | undefined,
): IntelligencePropertyOption | null {
  if (overrideCode) {
    const matched = options.find((p) => p.property_code === overrideCode);
    if (matched) return matched;
  }
  return defaultProp;
}

/**
 * Derive common processed ingestion coverage across applicable configured
 * analytical sources for the active store (GSC, GA4, Ads; WooCommerce excluded).
 */
export function resolveStoreReportingCoverage(input: {
  channels: ChannelCapabilityBindings;
  overrides?: {
    gsc?: string | null;
    ga4?: string | null;
    ads?: string | null;
  };
  defaultDays?: number;
}): StoreCoverageWindowSummary {
  const defaultDays = input.defaultDays ?? DEFAULT_WINDOW_DAYS;
  const activePairs: Array<{
    channel: AnalyticalChannelKey;
    prop: IntelligencePropertyOption | null;
  }> = [
    {
      channel: "gsc",
      prop: resolveActiveProperty(
        input.channels.gsc,
        input.channels.defaultGsc,
        input.overrides?.gsc,
      ),
    },
    {
      channel: "ga4",
      prop: resolveActiveProperty(
        input.channels.ga4,
        input.channels.defaultGa4,
        input.overrides?.ga4,
      ),
    },
    {
      channel: "ads",
      prop: resolveActiveProperty(
        input.channels.ads,
        input.channels.defaultAds,
        input.overrides?.ads,
      ),
    },
  ];

  const sources: ResolvedSourceCoverage[] = [];
  for (const { channel, prop } of activePairs) {
    if (!prop) continue;
    const intervals = normalizeIntervals(prop);
    const first = intervals[0];
    const last = intervals[intervals.length - 1];
    sources.push({
      channel,
      label: CHANNEL_LABELS[channel],
      propertyCode: prop.property_code,
      intervals,
      coverageStartDate: first?.start ?? prop.coverage_start_date ?? null,
      coverageEndDate: last?.end ?? prop.coverage_end_date ?? null,
      maxObservedFactDate: prop.max_observed_fact_date ?? null,
      lastSucceededImportAt: prop.last_succeeded_import_at ?? null,
      reportingTimezone: prop.reporting_timezone ?? null,
    });
  }

  const coveredSources = sources.filter((s) => s.intervals.length > 0);
  if (coveredSources.length === 0) {
    return {
      sources,
      coveredSources,
      commonIntervals: [],
      commonStartDate: null,
      commonEndDate: null,
      defaultWindow: null,
    };
  }

  let commonIntervals: CoverageDateInterval[] = [
    ...(coveredSources[0]?.intervals ?? []),
  ];
  for (let i = 1; i < coveredSources.length; i += 1) {
    commonIntervals = intersectCoverageIntervals(
      commonIntervals,
      coveredSources[i]?.intervals ?? [],
    );
  }

  const firstCommon = commonIntervals[0];
  const lastCommon = commonIntervals[commonIntervals.length - 1];
  const commonEndDate = lastCommon?.end ?? null;

  return {
    sources,
    coveredSources,
    commonIntervals,
    commonStartDate: firstCommon?.start ?? null,
    commonEndDate,
    defaultWindow: commonEndDate
      ? buildWindowEndingOn(commonEndDate, defaultDays)
      : null,
  };
}

/**
 * Evaluate how well the active reporting window [dateFrom, dateTo] is covered
 * by processed ingestion intervals and whether any configured source appears stale.
 */
export function evaluateProcessedWindowCoverage(input: {
  summary: StoreCoverageWindowSummary;
  dateFrom: string;
  dateTo: string;
  referenceDate?: Date;
}): ProcessedWindowCoverageEvaluation {
  const requestedDays = computeInclusiveDays(input.dateFrom, input.dateTo);
  const safeRequestedDays =
    Number.isFinite(requestedDays) && requestedDays > 0 ? requestedDays : 0;

  const todayIso = formatLocalIsoDate(input.referenceDate ?? new Date());
  const staleCutoffToday = shiftIsoDate(todayIso, -STALE_LAG_THRESHOLD_DAYS);

  const newestCoveredEnd = input.summary.coveredSources.reduce<string | null>(
    (acc, s) => {
      if (!s.coverageEndDate) return acc;
      if (!acc || s.coverageEndDate > acc) return s.coverageEndDate;
      return acc;
    },
    null,
  );
  const staleCutoffPeer = newestCoveredEnd
    ? shiftIsoDate(newestCoveredEnd, -STALE_LAG_THRESHOLD_DAYS)
    : null;

  const perSource: SourceWindowCoverageCheck[] = input.summary.sources.map(
    (s) => {
      const coveredDays =
        s.intervals.length > 0
          ? countCoveredDaysInWindow(s.intervals, input.dateFrom, input.dateTo)
          : 0;
      const uncoveredDays = Math.max(0, safeRequestedDays - coveredDays);
      const hasAnyCoverage = s.intervals.length > 0;
      const isPartiallyCovered = hasAnyCoverage
        ? uncoveredDays > 0
        : safeRequestedDays > 0;
      const isStale = Boolean(
        s.coverageEndDate &&
        (s.coverageEndDate <= staleCutoffToday ||
          (staleCutoffPeer !== null && s.coverageEndDate <= staleCutoffPeer)),
      );
      return {
        channel: s.channel,
        label: s.label,
        propertyCode: s.propertyCode,
        coverageStartDate: s.coverageStartDate,
        coverageEndDate: s.coverageEndDate,
        maxObservedFactDate: s.maxObservedFactDate,
        lastSucceededImportAt: s.lastSucceededImportAt,
        requestedDays: safeRequestedDays,
        coveredDays,
        uncoveredDays,
        hasAnyCoverage,
        isPartiallyCovered,
        isStale,
      };
    },
  );

  const partialSourceLabels = perSource
    .filter((s) => s.isPartiallyCovered)
    .map((s) => s.label);
  const staleSourceLabels = perSource
    .filter((s) => s.isStale)
    .map((s) => s.label);

  const hasPartialCoverage = partialSourceLabels.length > 0;
  const hasStaleSources = staleSourceLabels.length > 0;

  let badgeLabel: string | null = null;
  if (hasPartialCoverage && hasStaleSources) {
    badgeLabel = "Partial · stale source";
  } else if (hasPartialCoverage) {
    badgeLabel = "Partial coverage";
  } else if (hasStaleSources) {
    badgeLabel = "Stale source data";
  }

  const sourceParts = perSource.map((s) =>
    s.coverageEndDate
      ? `${s.label} through ${s.coverageEndDate} (${s.coveredDays}/${s.requestedDays}d)`
      : `${s.label} no succeeded import`,
  );

  const summaryText =
    sourceParts.length > 0
      ? `Processed ingestion coverage: ${sourceParts.join(" · ")}. Uncovered dates are not zero; processed ranges reflect succeeded imports and do not guarantee source finality.`
      : "No analytical channel coverage metadata is configured for this store.";

  return {
    requestedFrom: input.dateFrom,
    requestedTo: input.dateTo,
    requestedDays: safeRequestedDays,
    perSource,
    hasPartialCoverage,
    hasStaleSources,
    partialSourceLabels,
    staleSourceLabels,
    badgeLabel,
    summaryText,
  };
}
