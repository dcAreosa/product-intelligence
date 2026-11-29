import type { ComparisonDelta, MetricRegistryEntry } from "./intelligence";

export function formatPct(value: number | null): string {
  if (value === null) return "—";
  return `${(value * 100).toFixed(2)}%`;
}

export function formatPos(value: number | null): string {
  if (value === null) return "—";
  return value.toFixed(2);
}

export function formatCurrencyAmount(
  value: number | string | null | undefined,
  currency: string,
  subCentPrecision = false,
): string {
  if (value === null || value === undefined) return "—";
  const num = Number(value);
  if (Number.isNaN(num)) return `${value} ${currency}`;
  if (subCentPrecision && num !== 0 && Math.abs(num) < 0.01) {
    return `${num.toFixed(4)} ${currency}`;
  }
  return `${num.toFixed(2)} ${currency}`;
}

export function formatDecimalCount(
  value: number | string | null | undefined,
): string {
  if (value === null || value === undefined) return "—";
  const num = Number(value);
  if (Number.isNaN(num)) return String(value);
  return num.toLocaleString(undefined, {
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  });
}

export function formatRoas(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return `${Number(value).toFixed(2)}x`;
}

export function formatMetricValue(
  metricId: string,
  value: number | string | null | undefined,
  currency: string,
): string {
  if (value === null || value === undefined) return "—";
  if (metricId === "gsc_ctr" || metricId === "ads_ctr") {
    return `${(Number(value) * 100).toFixed(2)}%`;
  }
  if (metricId === "gsc_avg_position") {
    return formatPos(Number(value));
  }
  if (metricId === "ads_roas") {
    return formatRoas(Number(value));
  }
  if (metricId === "ads_cpc") {
    const num = Number(value);
    return Number.isNaN(num)
      ? `${value} ${currency}`
      : `${num.toFixed(4)} ${currency}`;
  }
  if (
    metricId === "woo_price" ||
    metricId === "ga4_item_revenue" ||
    metricId === "ads_cost" ||
    metricId === "ads_conversion_value"
  ) {
    return formatCurrencyAmount(value, currency, metricId.startsWith("ads_"));
  }
  if (metricId === "ads_conversions") {
    return formatDecimalCount(value);
  }
  if (typeof value === "number") {
    return value.toLocaleString();
  }
  return String(value);
}

export function formatDeltaSummary(
  delta: ComparisonDelta | undefined,
  metricDef: Pick<MetricRegistryEntry, "metric_id">,
  currency: string,
): string {
  if (!delta) return "";
  if (!delta.comparable) {
    return delta.non_comparable_reason ?? "Not comparable";
  }
  if (delta.absolute_change === null) {
    return "No numeric delta";
  }

  const absNum = Number(delta.absolute_change);
  const sign = absNum > 0 ? "+" : "";
  let absFormatted: string;
  if (metricDef.metric_id === "gsc_ctr" || metricDef.metric_id === "ads_ctr") {
    const pp = delta.percentage_point_change ?? absNum * 100;
    const ppSign = pp > 0 ? "+" : "";
    absFormatted = `${ppSign}${pp.toFixed(2)} pp`;
  } else if (metricDef.metric_id === "gsc_avg_position") {
    absFormatted = `${sign}${absNum.toFixed(2)} pos`;
  } else if (metricDef.metric_id === "ads_roas") {
    absFormatted = `${sign}${absNum.toFixed(2)}x`;
  } else if (metricDef.metric_id === "ads_cpc") {
    absFormatted = `${sign}${absNum.toFixed(4)} ${currency}`;
  } else if (
    metricDef.metric_id === "woo_price" ||
    metricDef.metric_id === "ga4_item_revenue" ||
    metricDef.metric_id === "ads_cost" ||
    metricDef.metric_id === "ads_conversion_value"
  ) {
    absFormatted = `${sign}${absNum.toFixed(2)} ${currency}`;
  } else if (metricDef.metric_id === "ads_conversions") {
    absFormatted = `${sign}${formatDecimalCount(absNum)}`;
  } else {
    absFormatted = `${sign}${absNum.toLocaleString()}`;
  }

  const relPart =
    delta.relative_change !== null
      ? ` (${delta.relative_change > 0 ? "+" : ""}${(delta.relative_change * 100).toFixed(1)}%)`
      : " (rel: —)";
  return `${absFormatted}${relPart}`;
}

export function formatDate(value: string | null): string {
  if (!value) return "—";
  return value.slice(0, 10);
}

export function formatPropertyOptionLabel(prop: {
  display_name: string;
  property_code: string;
  ga4_property_id?: string | null;
  lifecycle_status?: string | null;
  is_preferred?: boolean;
}): string {
  const idPart = prop.ga4_property_id
    ? `ID ${prop.ga4_property_id}`
    : prop.property_code;
  const tag =
    prop.lifecycle_status === "legacy"
      ? "Legacy"
      : prop.is_preferred
        ? "Default"
        : "Active";
  return `${prop.display_name} (${idPart} · ${tag})`;
}

export function formatAvailabilitySummary(avail: {
  state: string;
  source_kind: string | null;
  property_code: string | null;
  external_property_id?: string | null;
  lifecycle_status?: string | null;
  is_preferred?: boolean | null;
  latest_data_date: string | null;
  last_import_at: string | null;
  note: string;
}): string {
  const idLabel = avail.external_property_id
    ? `${avail.property_code ?? "—"} / ID ${avail.external_property_id}`
    : (avail.property_code ?? "unconfigured");
  const freshness = avail.latest_data_date
    ? `latest data ${avail.latest_data_date}, synced ${formatDate(avail.last_import_at)}`
    : `synced ${formatDate(avail.last_import_at)}`;
  return `[${idLabel}, ${avail.source_kind ?? "none"}, ${freshness}] ${avail.note}`;
}
