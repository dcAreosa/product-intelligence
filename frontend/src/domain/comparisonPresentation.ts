import type {
  AnalyticalQuality,
  ComparisonDelta,
  ComparisonPeriodSlice,
  MetricRegistryEntry,
  ProductAdsDailyPoint,
  ProductGa4DailyPoint,
  ProductGscDailyPoint,
} from "../api/intelligence";
import {
  formatDecimalCount,
  formatPos,
  formatRoas,
  normalizeSignedZero,
} from "../api/intelligenceFormat";
import {
  type AnalyticalMetricStatus,
  type MetricFormatUnit,
  deriveChannelMetricStatus,
  formatStockStatusLabel,
} from "./analyticalFormat";
import type { StoreCapabilities } from "./capabilities";
import type { PriceTaxBasis } from "./priceTaxBasis";
import { formatPriceTaxBasis } from "./priceTaxBasis";
import { buildDateSpine } from "./trendSeries";

export type MetricSourceGroup = "woocommerce" | "gsc" | "ga4" | "google_ads";

export const METRIC_SOURCE_GROUP_META: Record<
  MetricSourceGroup,
  { label: string; short: string; grainNote: string }
> = {
  woocommerce: {
    label: "Commercial Snapshot",
    short: "Commercial",
    grainNote: "Point-in-time WooCommerce catalog snapshot",
  },
  gsc: {
    label: "Organic Search (GSC)",
    short: "Organic (GSC)",
    grainNote: "Search page/day URL grain",
  },
  ga4: {
    label: "Behavioral (GA4)",
    short: "Behavioral (GA4)",
    grainNote: "Event-based item/day grain (distinct from WooCommerce orders)",
  },
  google_ads: {
    label: "Paid Shopping (Ads)",
    short: "Paid (Ads)",
    grainNote: "SKU-attributed Shopping feed totals",
  },
};

const CONTEXTUAL_CORE_METRIC_ORDER = [
  "woo_price",
  "woo_stock_status",
  "gsc_clicks",
  "gsc_ctr",
  "ga4_items_viewed",
  "ga4_item_revenue",
  "ads_cost",
  "ads_roas",
] as const;

const MONETARY_GA4_METRICS = new Set(["ga4_item_revenue"]);
const MONETARY_ADS_METRICS = new Set([
  "ads_cost",
  "ads_conversion_value",
  "ads_cpc",
]);

/**
 * Selects a contextual core KPI preset (~6-8 metrics) strictly from backend METRIC_REGISTRY
 * entries, automatically omitting unconfigured channels in catalog-only or partial stores.
 */
export function selectContextualCoreMetricIds(
  definitions: MetricRegistryEntry[],
  capabilities: StoreCapabilities,
): string[] {
  const available = new Set(
    filterDefinitionsByCapabilities(definitions, capabilities).map(
      (d) => d.metric_id,
    ),
  );
  const core = CONTEXTUAL_CORE_METRIC_ORDER.filter((id) => available.has(id));
  if (core.length > 0) return [...core];
  return [...available].slice(0, 8);
}

export function filterDefinitionsByCapabilities(
  definitions: MetricRegistryEntry[],
  capabilities: StoreCapabilities,
): MetricRegistryEntry[] {
  return definitions.filter((def) => {
    if (def.source_system === "woocommerce") return true;
    if (def.source_system === "gsc") return capabilities.channels.hasGsc;
    if (def.source_system === "ga4") return capabilities.channels.hasGa4;
    if (def.source_system === "google_ads") return capabilities.channels.hasAds;
    return true;
  });
}

export function mapMetricUnitToFormatUnit(
  metricId: string,
  unit: string,
): MetricFormatUnit {
  if (metricId === "woo_stock_status") return "raw";
  if (metricId === "ads_roas" || unit === "roas") return "roas";
  if (metricId === "gsc_ctr" || metricId === "ads_ctr" || unit === "ratio") {
    return "ratio";
  }
  if (metricId === "gsc_avg_position" || unit === "position") return "rank";
  if (
    metricId === "woo_price" ||
    metricId === "ga4_item_revenue" ||
    metricId === "ads_cost" ||
    metricId === "ads_conversion_value" ||
    metricId === "ads_cpc" ||
    unit === "currency"
  ) {
    return "currency";
  }
  if (metricId === "ads_conversions") return "decimal";
  if (unit === "count" || unit === "integer") return "count";
  return "raw";
}

export function formatMetricRowUnitLabel(
  def: MetricRegistryEntry,
  currency: string,
  priceTaxBasis?: PriceTaxBasis | null,
): string {
  if (def.metric_id === "woo_stock_status") return "snapshot status";
  if (def.metric_id === "woo_price") {
    if (priceTaxBasis) {
      return `${currency} (snapshot · ${formatPriceTaxBasis(priceTaxBasis).compactTag})`;
    }
    return `${currency} (snapshot)`;
  }
  if (def.metric_id === "ga4_item_revenue") return `${currency} (GA4 events)`;
  if (
    def.metric_id === "ads_cost" ||
    def.metric_id === "ads_conversion_value" ||
    def.metric_id === "ads_cpc"
  ) {
    return `${currency} (Shopping)`;
  }
  if (def.metric_id === "gsc_avg_position") return "avg rank (lower is better)";
  if (def.metric_id === "gsc_ctr" || def.metric_id === "ads_ctr") return "%";
  if (def.metric_id === "ads_roas") return "attributed ratio";
  return "count";
}

export function resolveMetricCurrency(
  def: MetricRegistryEntry,
  catalogCurrency: string,
  quality?: AnalyticalQuality | null,
): string {
  if (def.source_system === "ga4") {
    return quality?.ga4_currency ?? catalogCurrency;
  }
  if (def.source_system === "google_ads") {
    return quality?.ads_currency ?? catalogCurrency;
  }
  return catalogCurrency;
}

export interface EvaluatedComparisonCell {
  rawValue: number | string | null;
  displayValue: number | string | null;
  status: AnalyticalMetricStatus;
  reason: string | null;
  unit: MetricFormatUnit;
  currency: string;
  subCentPrecision: boolean;
}

/**
 * Evaluates a single metric cell inside a ComparisonPeriodSlice while preserving
 * all 7 AnalyticalMetricStatus states and fail-closed currency & ambiguity guards.
 */
export function evaluateComparisonSliceMetric(input: {
  def: MetricRegistryEntry;
  slice: ComparisonPeriodSlice;
  catalogCurrency: string;
  quality?: AnalyticalQuality | null;
}): EvaluatedComparisonCell {
  const { def, slice, catalogCurrency, quality } = input;
  const rawValue = slice.metrics[def.metric_id] ?? null;
  const unit = mapMetricUnitToFormatUnit(def.metric_id, def.unit);
  const currency = resolveMetricCurrency(def, catalogCurrency, quality);
  const subCentPrecision =
    def.metric_id === "ads_cpc" ||
    def.metric_id === "ads_cost" ||
    def.metric_id === "ads_conversion_value";

  if (def.source_system === "woocommerce") {
    const displayValue =
      def.metric_id === "woo_stock_status" && typeof rawValue === "string"
        ? formatStockStatusLabel(rawValue)
        : rawValue;
    const status: AnalyticalMetricStatus =
      rawValue === null || rawValue === ""
        ? "not_observed"
        : typeof rawValue === "number" && rawValue === 0
          ? "observed_zero"
          : "observed";
    return {
      rawValue,
      displayValue,
      status,
      reason: "Point-in-time WooCommerce catalog snapshot.",
      unit,
      currency,
      subCentPrecision: false,
    };
  }

  if (def.source_system === "gsc") {
    const derived = deriveChannelMetricStatus({
      value: rawValue,
      availabilityState: slice.gsc_availability.state,
      availabilityNote: slice.gsc_availability.note,
    });
    return {
      rawValue,
      displayValue: rawValue,
      status: derived.status,
      reason: derived.reason,
      unit,
      currency,
      subCentPrecision: false,
    };
  }

  if (def.source_system === "ga4") {
    const ga4CurrencyMismatch =
      quality !== null &&
      quality !== undefined &&
      quality.currency_compatible === false;
    const derived = deriveChannelMetricStatus({
      value: rawValue,
      availabilityState: slice.ga4_availability.state,
      availabilityNote: slice.ambiguous_note ?? slice.ga4_availability.note,
      isAmbiguousSku: slice.ambiguous_sku_withheld,
      isCurrencyWithheld:
        MONETARY_GA4_METRICS.has(def.metric_id) && ga4CurrencyMismatch,
      currencyNote: ga4CurrencyMismatch
        ? `Currency mismatch between catalog (${quality.catalog_currency}) and GA4 (${quality.ga4_currency ?? "unknown"}). GA4 Item Revenue is withheld.`
        : null,
    });
    return {
      rawValue,
      displayValue: derived.status === "withheld" ? null : rawValue,
      status: derived.status,
      reason: derived.reason,
      unit,
      currency,
      subCentPrecision: false,
    };
  }

  // Google Ads
  const adsCurrencyMismatch =
    quality !== null &&
    quality !== undefined &&
    quality.ads_currency_compatible === false;
  const derived = deriveChannelMetricStatus({
    value: rawValue,
    availabilityState: slice.ads_availability?.state,
    availabilityNote: slice.ads_ambiguous_note ?? slice.ads_availability?.note,
    isAmbiguousSku: Boolean(slice.ads_ambiguous_sku_withheld),
    isCurrencyWithheld:
      MONETARY_ADS_METRICS.has(def.metric_id) && adsCurrencyMismatch,
    currencyNote: adsCurrencyMismatch
      ? `Currency mismatch between catalog (${quality.catalog_currency}) and Google Ads (${quality.ads_currency ?? "unknown"}). Paid Shopping monetary metrics are withheld.`
      : null,
  });
  return {
    rawValue,
    displayValue: derived.status === "withheld" ? null : rawValue,
    status: derived.status,
    reason: derived.reason,
    unit,
    currency,
    subCentPrecision,
  };
}

export interface FormattedComparisonDelta {
  comparable: boolean;
  text: string;
  reason: string | null;
  tone: "ok" | "danger" | "neutral";
}

/**
 * Formats a backend-computed ComparisonDelta without inventing unsupported
 * percentage changes when baseline is zero, missing, or incompatible.
 */
export function formatComparisonDeltaCell(
  delta: ComparisonDelta | undefined,
  def: MetricRegistryEntry,
  currency: string,
): FormattedComparisonDelta {
  if (!delta) {
    return {
      comparable: false,
      text: "—",
      reason: "No comparison delta returned for this metric.",
      tone: "neutral",
    };
  }

  if (!delta.comparable) {
    return {
      comparable: false,
      text: "Not comparable",
      reason:
        delta.non_comparable_reason ??
        "Observations cannot be reliably compared for this metric.",
      tone: "neutral",
    };
  }

  if (delta.absolute_change === null || delta.absolute_change === undefined) {
    return {
      comparable: true,
      text: "—",
      reason: null,
      tone: "neutral",
    };
  }

  const absNum = Number(delta.absolute_change);
  if (Number.isNaN(absNum)) {
    return {
      comparable: true,
      text: String(delta.absolute_change),
      reason: null,
      tone: "neutral",
    };
  }

  let absStr: string;
  if (def.metric_id === "gsc_ctr" || def.metric_id === "ads_ctr") {
    const pp = normalizeSignedZero(
      delta.percentage_point_change ?? absNum * 100,
      2,
    );
    const ppSign = pp > 0 ? "+" : "";
    absStr = `${ppSign}${pp.toFixed(2)} pp`;
  } else if (def.metric_id === "gsc_avg_position") {
    const norm = normalizeSignedZero(absNum, 2);
    const sign = norm > 0 ? "+" : "";
    absStr = `${sign}${formatPos(norm)} pos`;
  } else if (def.metric_id === "ads_roas") {
    const norm = normalizeSignedZero(absNum, 2);
    const sign = norm > 0 ? "+" : "";
    absStr = `${sign}${formatRoas(norm)}`;
  } else if (
    def.metric_id === "ads_cpc" ||
    def.metric_id === "woo_price" ||
    def.metric_id === "ga4_item_revenue" ||
    def.metric_id === "ads_cost" ||
    def.metric_id === "ads_conversion_value"
  ) {
    const norm = normalizeSignedZero(absNum, 2);
    const sign = norm > 0 ? "+" : "";
    const formatted = norm.toLocaleString("en-US", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
    absStr = `${sign}${formatted} ${currency}`;
  } else if (def.metric_id === "ads_conversions") {
    const norm = normalizeSignedZero(absNum, 2);
    const sign = norm > 0 ? "+" : "";
    absStr = `${sign}${formatDecimalCount(norm)}`;
  } else {
    const norm = normalizeSignedZero(absNum, 0);
    const sign = norm > 0 ? "+" : "";
    absStr = `${sign}${norm.toLocaleString("en-US")}`;
  }

  let relPart = "";
  if (
    delta.relative_change !== null &&
    delta.relative_change !== undefined &&
    Number.isFinite(delta.relative_change)
  ) {
    const relPct = normalizeSignedZero(delta.relative_change * 100, 1);
    const relSign = relPct > 0 ? "+" : "";
    relPart = ` (${relSign}${relPct.toFixed(1)}%)`;
  }

  // Lower rank is better for gsc_avg_position; neutral for cost/price
  let tone: "ok" | "danger" | "neutral" = "neutral";
  if (absNum !== 0) {
    if (def.metric_id === "gsc_avg_position") {
      tone = absNum < 0 ? "ok" : "danger";
    } else if (
      def.metric_id !== "woo_price" &&
      def.metric_id !== "ads_cost" &&
      def.metric_id !== "ads_cpc"
    ) {
      tone = absNum > 0 ? "ok" : "danger";
    }
  }

  return {
    comparable: true,
    text: `${absStr}${relPart}`,
    reason: null,
    tone,
  };
}

export interface DayAlignedPoint {
  dayIndex: number;
  dayLabel: string;
  currentDate: string;
  previousDate: string;
  currentValue: number | null;
  previousValue: number | null;
}

/**
 * Aligns current and previous reporting period daily trends onto Day 1..N.
 * Preserves unobserved calendar days strictly as `null` (never coerced to 0).
 */
export function buildDayAlignedPeriodSeries(input: {
  currentDateFrom: string;
  currentDateTo: string;
  previousDateFrom: string;
  previousDateTo: string;
  currentPoints: Array<{ date: string; value: number | null }>;
  previousPoints: Array<{ date: string; value: number | null }>;
}): DayAlignedPoint[] {
  const currentSpine = buildDateSpine(
    input.currentDateFrom,
    input.currentDateTo,
  );
  const previousSpine = buildDateSpine(
    input.previousDateFrom,
    input.previousDateTo,
  );
  const length = Math.max(currentSpine.length, previousSpine.length);

  const curMap = new Map<string, number | null>();
  for (const pt of input.currentPoints) {
    curMap.set(pt.date.slice(0, 10), pt.value);
  }
  const prevMap = new Map<string, number | null>();
  for (const pt of input.previousPoints) {
    prevMap.set(pt.date.slice(0, 10), pt.value);
  }

  const out: DayAlignedPoint[] = [];
  for (let i = 0; i < length; i += 1) {
    const cDate = currentSpine[i] ?? "";
    const pDate = previousSpine[i] ?? "";
    out.push({
      dayIndex: i + 1,
      dayLabel: `Day ${i + 1}`,
      currentDate: cDate,
      previousDate: pDate,
      currentValue:
        cDate && curMap.has(cDate) ? (curMap.get(cDate) ?? null) : null,
      previousValue:
        pDate && prevMap.has(pDate) ? (prevMap.get(pDate) ?? null) : null,
    });
  }
  return out;
}

export function extractDailySeriesForMetric(
  slice: ComparisonPeriodSlice,
  metricId: string,
  currencyCompatible: boolean,
  adsCurrencyCompatible: boolean,
): Array<{ date: string; value: number | null }> {
  if (metricId === "gsc_clicks" || metricId === "gsc_impressions") {
    return slice.gsc_daily_trend.map((pt: ProductGscDailyPoint) => ({
      date: pt.report_date,
      value: metricId === "gsc_clicks" ? pt.clicks : pt.impressions,
    }));
  }
  if (
    metricId === "ga4_items_viewed" ||
    metricId === "ga4_items_purchased" ||
    metricId === "ga4_item_revenue"
  ) {
    if (slice.ambiguous_sku_withheld) return [];
    if (metricId === "ga4_item_revenue" && !currencyCompatible) return [];
    return slice.ga4_daily_trend.map((pt: ProductGa4DailyPoint) => {
      if (metricId === "ga4_items_viewed") {
        return { date: pt.report_date, value: pt.items_viewed };
      }
      if (metricId === "ga4_items_purchased") {
        return { date: pt.report_date, value: pt.items_purchased };
      }
      const num = pt.item_revenue !== null ? Number(pt.item_revenue) : null;
      return {
        date: pt.report_date,
        value: num !== null && !Number.isNaN(num) ? num : null,
      };
    });
  }
  if (
    metricId === "ads_clicks" ||
    metricId === "ads_cost" ||
    metricId === "ads_conversion_value"
  ) {
    if (slice.ads_ambiguous_sku_withheld) return [];
    if (
      (metricId === "ads_cost" || metricId === "ads_conversion_value") &&
      !adsCurrencyCompatible
    ) {
      return [];
    }
    return (slice.ads_daily_trend ?? []).map((pt: ProductAdsDailyPoint) => {
      if (metricId === "ads_clicks") {
        return { date: pt.report_date, value: pt.clicks };
      }
      const raw = metricId === "ads_cost" ? pt.cost : pt.conversion_value;
      const num = raw !== null ? Number(raw) : null;
      return {
        date: pt.report_date,
        value: num !== null && !Number.isNaN(num) ? num : null,
      };
    });
  }
  return [];
}
