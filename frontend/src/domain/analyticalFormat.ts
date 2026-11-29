import type { components } from "../api/generated/schema";
import type {
  SourceAvailabilityState,
  SourceCoverageWindow,
} from "../api/intelligence";
import {
  formatCurrencyAmount,
  formatDecimalCount,
  formatPct,
  formatPos,
  formatRoas,
} from "../api/intelligenceFormat";
import { isValidIsoDate } from "../routing/urlState";
import type { SemanticTone } from "../theme/pipTheme";

export type AnalyticalMetricStatus =
  components["schemas"]["AiSupportingMetricResponse"]["status"];

export type AnalyticalCoverageStatus = NonNullable<
  components["schemas"]["AiSupportingMetricResponse"]["coverage_status"]
>;

export type MetricFormatUnit =
  "currency" | "count" | "decimal" | "ratio" | "rank" | "roas" | "raw";

export const METRIC_STATUS_META: Record<
  AnalyticalMetricStatus,
  { short: string; symbol: string; aria: string }
> = {
  observed: {
    short: "Observed",
    symbol: "●",
    aria: "Observed metric value",
  },
  observed_zero: {
    short: "Verified zero",
    symbol: "0",
    aria: "Verified zero observation",
  },
  not_observed: {
    short: "Not observed",
    symbol: "—",
    aria: "Not observed in reporting window (not zero)",
  },
  ambiguous_identity: {
    short: "Ambiguous SKU",
    symbol: "!",
    aria: "Withheld due to ambiguous product identity",
  },
  withheld: {
    short: "Withheld",
    symbol: "⊘",
    aria: "Withheld due to instrumentation, property, or currency policy",
  },
  incompatible: {
    short: "Not comparable",
    symbol: "≠",
    aria: "Incompatible analytical grain, period, or currency",
  },
  insufficient_evidence: {
    short: "Insufficient",
    symbol: "?",
    aria: "Insufficient evidence or sample size below minimum threshold",
  },
};

export function formatAnalyticalValue(
  value: number | string | null | undefined,
  unit: MetricFormatUnit,
  currency = "EUR",
  subCentPrecision = false,
): string {
  if (value === null || value === undefined || value === "") {
    return "—";
  }
  switch (unit) {
    case "currency":
      return formatCurrencyAmount(value, currency, subCentPrecision);
    case "count": {
      const num = Number(value);
      return Number.isNaN(num) ? String(value) : num.toLocaleString("en-US");
    }
    case "decimal":
      return formatDecimalCount(value);
    case "ratio": {
      const num = Number(value);
      return Number.isNaN(num) ? String(value) : formatPct(num);
    }
    case "rank": {
      const num = Number(value);
      return Number.isNaN(num) ? String(value) : formatPos(num);
    }
    case "roas": {
      const num = Number(value);
      return Number.isNaN(num) ? String(value) : formatRoas(num);
    }
    case "raw":
      return String(value);
  }
}

export function deriveCoverageStatus(
  window: Pick<SourceCoverageWindow, "covered_days" | "requested_days">,
): AnalyticalCoverageStatus {
  if (window.requested_days <= 0 || window.covered_days <= 0) {
    return "outside_coverage";
  }
  if (window.covered_days >= window.requested_days) {
    return "complete";
  }
  return "partial";
}

const ISO_DATETIME_WITH_TZ_RE =
  /^(\d{4}-\d{2}-\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d{1,9})?)?(Z|[+-]\d{2}:?\d{2})$/i;

/**
 * Formats timezone-aware ISO timestamps accurately by converting to real UTC (F06).
 * Never slices arbitrary offset timestamps and labels them UTC, and never invents dates
 * for malformed input.
 */
export function formatIngestionTimestamp(
  value: string | null | undefined,
): string {
  if (value === null || value === undefined) return "Not recorded";
  const trimmed = value.trim();
  if (!trimmed) return "Not recorded";

  if (isValidIsoDate(trimmed)) {
    return trimmed;
  }

  const match = ISO_DATETIME_WITH_TZ_RE.exec(trimmed);
  if (!match) {
    return "Invalid timestamp";
  }

  const datePart = match[1];
  const hour = Number(match[2]);
  const minute = Number(match[3]);
  const second = match[4] !== undefined ? Number(match[4]) : 0;
  if (
    !datePart ||
    !isValidIsoDate(datePart) ||
    hour > 23 ||
    minute > 59 ||
    second > 59
  ) {
    return "Invalid timestamp";
  }

  const parsedMs = Date.parse(trimmed);
  if (Number.isNaN(parsedMs)) {
    return "Invalid timestamp";
  }

  const d = new Date(parsedMs);
  const yyyy = d.getUTCFullYear();
  const mm = String(d.getUTCMonth() + 1).padStart(2, "0");
  const dd = String(d.getUTCDate()).padStart(2, "0");
  const hh = String(d.getUTCHours()).padStart(2, "0");
  const min = String(d.getUTCMinutes()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd} ${hh}:${min} UTC`;
}

const NAMED_HTML_ENTITIES: Record<string, string> = {
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  apos: "'",
  nbsp: " ",
  ndash: "–",
  mdash: "—",
  euro: "€",
  reg: "®",
  trade: "™",
  copy: "©",
};

/**
 * Safely decodes common HTML entities returned in WooCommerce titles/categories
 * (API-03, e.g. `&amp;`, `&#039;`) purely via string replacement—never innerHTML.
 */
export function decodeHtmlEntities(value: string | null | undefined): string {
  if (!value) return "";
  return value.replace(
    /&(#x[0-9a-fA-F]+|#\d+|[a-zA-Z]+);/g,
    (match, token: string) => {
      if (token.startsWith("#x") || token.startsWith("#X")) {
        const code = Number.parseInt(token.slice(2), 16);
        return Number.isFinite(code) && code > 0 && code <= 0x10ffff
          ? String.fromCodePoint(code)
          : match;
      }
      if (token.startsWith("#")) {
        const code = Number.parseInt(token.slice(1), 10);
        return Number.isFinite(code) && code > 0 && code <= 0x10ffff
          ? String.fromCodePoint(code)
          : match;
      }
      const mapped = NAMED_HTML_ENTITIES[token.toLowerCase()];
      return mapped ?? match;
    },
  );
}

export interface DerivedMetricCell {
  status: AnalyticalMetricStatus;
  reason: string | null;
}

/**
 * Maps a raw API metric value plus channel availability and ambiguity/currency metadata
 * to one of PIP's 7 explicit AnalyticalMetricStatus states.
 * Never coerces null/undefined to 0.
 */
export function deriveChannelMetricStatus(input: {
  value: number | string | null | undefined;
  availabilityState?: SourceAvailabilityState | null;
  availabilityNote?: string | null;
  isAmbiguousSku?: boolean;
  isCurrencyWithheld?: boolean;
  currencyNote?: string | null;
}): DerivedMetricCell {
  const {
    value,
    availabilityState,
    availabilityNote,
    isAmbiguousSku,
    isCurrencyWithheld,
    currencyNote,
  } = input;

  const isMissing = value === null || value === undefined || value === "";

  // Precedence 1: Explicit identity ambiguity always fails closed, even if a raw number was supplied.
  if (isAmbiguousSku || availabilityState === "observations_unmatched") {
    return {
      status: "ambiguous_identity",
      reason:
        availabilityNote?.trim() ||
        "Observations exist for a colliding identifier, but attribution is withheld to prevent misattribution.",
    };
  }

  // Precedence 2 (F04): Authoritative currency incompatibility always fails closed on any non-null
  // monetary value and on matched_available rows so incompatible currencies are never displayed.
  if (
    isCurrencyWithheld &&
    (!isMissing || availabilityState === "matched_available")
  ) {
    return {
      status: "withheld",
      reason:
        currencyNote?.trim() ||
        "Monetary metric withheld because catalog and analytics property currencies do not match.",
    };
  }

  // Precedence 3: Incomplete or failed channel import with missing value.
  if (availabilityState === "import_failed_or_incomplete" && isMissing) {
    return {
      status: "withheld",
      reason:
        availabilityNote?.trim() ||
        "Latest channel import failed or is incomplete.",
    };
  }

  // Precedence 4: Missing observation is never coerced to 0.
  if (isMissing) {
    return {
      status: "not_observed",
      reason:
        availabilityNote?.trim() ||
        "Not observed in the selected reporting window (missing rows do not prove zero activity).",
    };
  }

  // Precedence 5: Observed zero vs non-zero observed.
  const num = Number(value);
  if (!Number.isNaN(num) && num === 0) {
    return {
      status: "observed_zero",
      reason: "Verified zero observation recorded in the reporting window.",
    };
  }

  return {
    status: "observed",
    reason: availabilityNote?.trim() || null,
  };
}

export function formatStockStatusLabel(
  stockStatus: string,
  stockQuantity?: number | null,
): string {
  const base =
    stockStatus === "instock"
      ? "In stock"
      : stockStatus === "outofstock"
        ? "Out of stock"
        : stockStatus === "onbackorder"
          ? "Backorder"
          : stockStatus;
  if (stockQuantity !== null && stockQuantity !== undefined) {
    return `${base} (${stockQuantity.toLocaleString("en-US")})`;
  }
  return base;
}

export function getStockStatusTone(stockStatus: string): SemanticTone {
  if (stockStatus === "instock") return "ok";
  if (stockStatus === "onbackorder") return "warn";
  if (stockStatus === "outofstock") return "danger";
  return "neutral";
}

export function formatProductStatusLabel(status: string): string {
  if (status === "publish") return "Published";
  if (status === "draft") return "Draft";
  if (status === "private") return "Private";
  if (status === "archived") return "Archived";
  return status;
}

export function formatAvailabilityStateLabel(state: SourceAvailabilityState): {
  label: string;
  tone: SemanticTone;
} {
  switch (state) {
    case "matched_available":
      return { label: "Matched", tone: "ok" };
    case "no_observations_in_window":
      return { label: "No observations", tone: "neutral" };
    case "observations_unmatched":
      return { label: "Ambiguous / unmatched", tone: "warn" };
    case "import_failed_or_incomplete":
      return { label: "Import incomplete", tone: "danger" };
    case "never_imported":
      return { label: "Never imported", tone: "neutral" };
    case "not_configured":
      return { label: "Not configured", tone: "neutral" };
  }
}
