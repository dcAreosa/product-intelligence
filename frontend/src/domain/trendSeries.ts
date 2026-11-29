import type {
  ProductAdsDailyPoint,
  ProductGa4DailyPoint,
  ProductGscDailyPoint,
} from "../api/intelligence";

export interface GscChartDatum {
  date: string;
  clicks: number | null;
  impressions: number | null;
  ctr: number | null;
  avgPosition: number | null;
}

export interface Ga4ChartDatum {
  date: string;
  itemsViewed: number | null;
  itemsAddedToCart: number | null;
  itemsPurchased: number | null;
  itemRevenue: number | null;
}

export interface AdsChartDatum {
  date: string;
  impressions: number | null;
  clicks: number | null;
  cost: number | null;
  conversions: number | null;
  conversionValue: number | null;
}

/**
 * Enumerates every calendar date between dateFrom and dateTo inclusive (UTC-safe).
 * Capped at 366 days matching AnalyticalWindowPolicy.
 */
export function buildDateSpine(dateFrom: string, dateTo: string): string[] {
  const [fy, fm, fd] = dateFrom.split("-").map(Number);
  const [ty, tm, td] = dateTo.split("-").map(Number);
  if (
    fy === undefined ||
    fm === undefined ||
    fd === undefined ||
    ty === undefined ||
    tm === undefined ||
    td === undefined
  ) {
    return [];
  }
  const startMs = Date.UTC(fy, fm - 1, fd);
  const endMs = Date.UTC(ty, tm - 1, td);
  if (!Number.isFinite(startMs) || !Number.isFinite(endMs) || startMs > endMs) {
    return [];
  }

  const dates: string[] = [];
  const maxDays = 366;
  for (
    let ms = startMs, count = 0;
    ms <= endMs && count < maxDays;
    ms += 86_400_000, count += 1
  ) {
    const d = new Date(ms);
    const yyyy = d.getUTCFullYear();
    const mm = String(d.getUTCMonth() + 1).padStart(2, "0");
    const dd = String(d.getUTCDate()).padStart(2, "0");
    dates.push(`${yyyy}-${mm}-${dd}`);
  }
  return dates;
}

/**
 * Aligns sparse GSC daily observations onto the reporting-window calendar spine.
 * Unobserved dates strictly remain `null` so Recharts `connectNulls={false}` renders
 * honest gaps and never fabricates zero observations.
 */
export function buildGapHonestGscSeries(
  points: ProductGscDailyPoint[],
  dateFrom: string,
  dateTo: string,
): GscChartDatum[] {
  const byDate = new Map<string, ProductGscDailyPoint>();
  for (const pt of points) {
    byDate.set(pt.report_date.slice(0, 10), pt);
  }
  const spine = buildDateSpine(dateFrom, dateTo);
  const effectiveDates = spine.length > 0 ? spine : [...byDate.keys()].sort();

  return effectiveDates.map((date) => {
    const pt = byDate.get(date);
    return {
      date,
      clicks: pt ? pt.clicks : null,
      impressions: pt ? pt.impressions : null,
      ctr: pt ? pt.ctr : null,
      avgPosition: pt ? pt.avg_position : null,
    };
  });
}

export function buildGapHonestGa4Series(
  points: ProductGa4DailyPoint[],
  dateFrom: string,
  dateTo: string,
  currencyCompatible: boolean,
): Ga4ChartDatum[] {
  const byDate = new Map<string, ProductGa4DailyPoint>();
  for (const pt of points) {
    byDate.set(pt.report_date.slice(0, 10), pt);
  }
  const spine = buildDateSpine(dateFrom, dateTo);
  const effectiveDates = spine.length > 0 ? spine : [...byDate.keys()].sort();

  return effectiveDates.map((date) => {
    const pt = byDate.get(date);
    const parsedRev =
      pt && currencyCompatible && pt.item_revenue !== null
        ? Number(pt.item_revenue)
        : null;
    return {
      date,
      itemsViewed: pt ? pt.items_viewed : null,
      itemsAddedToCart: pt ? pt.items_added_to_cart : null,
      itemsPurchased: pt ? pt.items_purchased : null,
      itemRevenue:
        parsedRev !== null && !Number.isNaN(parsedRev) ? parsedRev : null,
    };
  });
}

export function buildGapHonestAdsSeries(
  points: ProductAdsDailyPoint[],
  dateFrom: string,
  dateTo: string,
  currencyCompatible = true,
): AdsChartDatum[] {
  const byDate = new Map<string, ProductAdsDailyPoint>();
  for (const pt of points) {
    byDate.set(pt.report_date.slice(0, 10), pt);
  }
  const spine = buildDateSpine(dateFrom, dateTo);
  const effectiveDates = spine.length > 0 ? spine : [...byDate.keys()].sort();

  return effectiveDates.map((date) => {
    const pt = byDate.get(date);
    const parsedCost =
      pt && currencyCompatible && pt.cost !== null ? Number(pt.cost) : null;
    const parsedConv = pt ? Number(pt.conversions) : null;
    const parsedConvVal =
      pt && currencyCompatible && pt.conversion_value !== null
        ? Number(pt.conversion_value)
        : null;
    return {
      date,
      impressions: pt ? pt.impressions : null,
      clicks: pt ? pt.clicks : null,
      cost:
        parsedCost !== null && !Number.isNaN(parsedCost) ? parsedCost : null,
      conversions:
        parsedConv !== null && !Number.isNaN(parsedConv) ? parsedConv : null,
      conversionValue:
        parsedConvVal !== null && !Number.isNaN(parsedConvVal)
          ? parsedConvVal
          : null,
    };
  });
}
