import type {
  AssortmentScope,
  IntelligenceSortField,
  SortDirection,
} from "../api/intelligence";
import type { StoreCapabilities } from "./capabilities";

export type ExplorerColumnPreset = "all" | "gsc" | "ga4" | "ads";

export type RequiredChannelKey = "gsc" | "ga4" | "google_ads";

export interface ExplorerWorkflowPreset {
  id: string;
  label: string;
  description: string;
  requiredChannels: readonly RequiredChannelKey[];
  assortment: AssortmentScope;
  stock: string | null;
  metricFilters: readonly string[];
  sortBy: IntelligenceSortField;
  sortDir: SortDirection;
  columnPreset: ExplorerColumnPreset;
}

/**
 * Six transparent, URL-backed commercial discovery presets for Products Explorer.
 * Every preset maps directly to existing server-side assortment, stock, metric-filter,
 * and sorting parameters — no hidden rules, shadow scores, or separate query engine.
 */
export const EXPLORER_WORKFLOW_PRESETS: readonly ExplorerWorkflowPreset[] = [
  {
    id: "organic_ctr_opportunities",
    label: "Organic CTR opportunities",
    description:
      "In-stock products with ≥ 100 GSC impressions and CTR ≤ 2.00% in the selected window, ranked by impressions.",
    requiredChannels: ["gsc"],
    assortment: "in_stock_now",
    stock: null,
    metricFilters: ["gsc_impressions:gte:100", "gsc_ctr:lte:0.02"],
    sortBy: "gsc_impressions",
    sortDir: "desc",
    columnPreset: "gsc",
  },
  {
    id: "low_reported_advertising_returns",
    label: "Low reported advertising returns",
    description:
      "In-stock products with ≥ 20 Ads Shopping spend and reported ROAS ≤ 2.0x in the selected window, ranked by spend.",
    requiredChannels: ["google_ads"],
    assortment: "in_stock_now",
    stock: null,
    metricFilters: ["ads_cost:gte:20", "ads_roas:lte:2.0"],
    sortBy: "ads_cost",
    sortDir: "desc",
    columnPreset: "ads",
  },
  {
    id: "high_interest_few_purchases",
    label: "High interest, few purchases",
    description:
      "In-stock products with ≥ 50 GA4 views and ≤ 1 recorded purchase in the selected window, ranked by views.",
    requiredChannels: ["ga4"],
    assortment: "in_stock_now",
    stock: null,
    metricFilters: ["ga4_items_viewed:gte:50", "ga4_items_purchased:lte:1"],
    sortBy: "ga4_items_viewed",
    sortDir: "desc",
    columnPreset: "ga4",
  },
  {
    id: "cart_activity_few_purchases",
    label: "Cart activity, few purchases",
    description:
      "In-stock products with ≥ 3 GA4 Add to Cart events and ≤ 1 recorded purchase in the selected window, ranked by Add to Cart.",
    requiredChannels: ["ga4"],
    assortment: "in_stock_now",
    stock: null,
    metricFilters: [
      "ga4_items_added_to_cart:gte:3",
      "ga4_items_purchased:lte:1",
    ],
    sortBy: "ga4_items_added_to_cart",
    sortDir: "desc",
    columnPreset: "ga4",
  },
  {
    id: "organic_traction_limited_paid_spend",
    label: "Organic traction, limited paid spend",
    description:
      "In-stock products with ≥ 5 GSC clicks and ≤ 15 Ads Shopping spend in the selected window, ranked by organic clicks.",
    requiredChannels: ["gsc", "google_ads"],
    assortment: "in_stock_now",
    stock: null,
    metricFilters: ["gsc_clicks:gte:5", "ads_cost:lte:15"],
    sortBy: "gsc_clicks",
    sortDir: "desc",
    columnPreset: "all",
  },
  {
    id: "out_of_stock_historical_spend",
    label: "Out-of-stock products with historical spend",
    description:
      "Currently out-of-stock products with ≥ 10 historical Ads Shopping spend in the selected window, ranked by spend.",
    requiredChannels: ["google_ads"],
    assortment: "all_catalogue",
    stock: "outofstock",
    metricFilters: ["ads_cost:gte:10"],
    sortBy: "ads_cost",
    sortDir: "desc",
    columnPreset: "ads",
  },
];

export function getMissingChannelsForPreset(
  preset: ExplorerWorkflowPreset,
  capabilities: StoreCapabilities,
): RequiredChannelKey[] {
  const missing: RequiredChannelKey[] = [];
  for (const ch of preset.requiredChannels) {
    if (ch === "gsc" && !capabilities.channels.hasGsc) missing.push("gsc");
    if (ch === "ga4" && !capabilities.channels.hasGa4) missing.push("ga4");
    if (ch === "google_ads" && !capabilities.channels.hasAds) {
      missing.push("google_ads");
    }
  }
  return missing;
}

export function formatMissingChannelsTooltip(
  missing: readonly RequiredChannelKey[],
): string {
  const labels = missing.map((ch) =>
    ch === "gsc" ? "GSC" : ch === "ga4" ? "GA4" : "Google Ads",
  );
  return `Requires ${labels.join(" + ")} configured for this store.`;
}

export function matchesWorkflowPreset(
  preset: ExplorerWorkflowPreset,
  current: {
    assortment: AssortmentScope;
    stock: string | null;
    metricFilters: readonly string[];
    sortBy: IntelligenceSortField;
    sortDir: SortDirection;
  },
): boolean {
  if (current.assortment !== preset.assortment) return false;
  if ((current.stock ?? null) !== preset.stock) return false;
  if (current.sortBy !== preset.sortBy) return false;
  if (current.sortDir !== preset.sortDir) return false;
  if (current.metricFilters.length !== preset.metricFilters.length) {
    return false;
  }
  const currentSet = new Set(current.metricFilters);
  return preset.metricFilters.every((token) => currentSet.has(token));
}

export interface ExplorerSortOptionMeta {
  value: IntelligenceSortField;
  label: string;
  group: "Commercial" | "Organic (GSC)" | "Behavioral (GA4)" | "Paid (Ads)";
  source: "woocommerce" | "gsc" | "ga4" | "google_ads";
}

/**
 * Complete catalog of all 19 server-supported Products Explorer sort fields,
 * aligned with backend `METRIC_REGISTRY` + `title`.
 */
export const EXPLORER_SORT_OPTIONS: readonly ExplorerSortOptionMeta[] = [
  {
    value: "title",
    label: "Product Title",
    group: "Commercial",
    source: "woocommerce",
  },
  {
    value: "price",
    label: "Snapshot Price",
    group: "Commercial",
    source: "woocommerce",
  },
  {
    value: "stock_quantity",
    label: "Snapshot Stock",
    group: "Commercial",
    source: "woocommerce",
  },
  {
    value: "gsc_clicks",
    label: "GSC Clicks",
    group: "Organic (GSC)",
    source: "gsc",
  },
  {
    value: "gsc_impressions",
    label: "GSC Impressions",
    group: "Organic (GSC)",
    source: "gsc",
  },
  {
    value: "gsc_ctr",
    label: "GSC CTR",
    group: "Organic (GSC)",
    source: "gsc",
  },
  {
    value: "gsc_position",
    label: "GSC Avg Position",
    group: "Organic (GSC)",
    source: "gsc",
  },
  {
    value: "ga4_items_viewed",
    label: "GA4 Items Viewed",
    group: "Behavioral (GA4)",
    source: "ga4",
  },
  {
    value: "ga4_items_added_to_cart",
    label: "GA4 Add to Cart",
    group: "Behavioral (GA4)",
    source: "ga4",
  },
  {
    value: "ga4_items_purchased",
    label: "GA4 Items Purchased",
    group: "Behavioral (GA4)",
    source: "ga4",
  },
  {
    value: "ga4_item_revenue",
    label: "GA4 Item Revenue",
    group: "Behavioral (GA4)",
    source: "ga4",
  },
  {
    value: "ads_cost",
    label: "Ads Shopping Spend",
    group: "Paid (Ads)",
    source: "google_ads",
  },
  {
    value: "ads_impressions",
    label: "Ads Impressions",
    group: "Paid (Ads)",
    source: "google_ads",
  },
  {
    value: "ads_clicks",
    label: "Ads Clicks",
    group: "Paid (Ads)",
    source: "google_ads",
  },
  {
    value: "ads_conversions",
    label: "Ads Conversions",
    group: "Paid (Ads)",
    source: "google_ads",
  },
  {
    value: "ads_conversion_value",
    label: "Ads Conv. Value",
    group: "Paid (Ads)",
    source: "google_ads",
  },
  {
    value: "ads_roas",
    label: "Ads ROAS",
    group: "Paid (Ads)",
    source: "google_ads",
  },
  {
    value: "ads_cpc",
    label: "Ads Avg CPC",
    group: "Paid (Ads)",
    source: "google_ads",
  },
  {
    value: "ads_ctr",
    label: "Ads CTR",
    group: "Paid (Ads)",
    source: "google_ads",
  },
];

const SORT_OPTION_BY_VALUE = new Map(
  EXPLORER_SORT_OPTIONS.map((opt) => [opt.value, opt]),
);

export function getGroupedSortOptions(capabilities: StoreCapabilities): Array<{
  group: string;
  items: Array<{ value: IntelligenceSortField; label: string }>;
}> {
  const groups = new Map<
    string,
    Array<{ value: IntelligenceSortField; label: string }>
  >();
  for (const opt of EXPLORER_SORT_OPTIONS) {
    if (opt.source === "gsc" && !capabilities.channels.hasGsc) continue;
    if (opt.source === "ga4" && !capabilities.channels.hasGa4) continue;
    if (opt.source === "google_ads" && !capabilities.channels.hasAds) continue;
    const list = groups.get(opt.group) ?? [];
    list.push({ value: opt.value, label: opt.label });
    groups.set(opt.group, list);
  }
  return Array.from(groups.entries()).map(([group, items]) => ({
    group,
    items,
  }));
}

export function formatSortFieldLabel(sortBy: IntelligenceSortField): string {
  return SORT_OPTION_BY_VALUE.get(sortBy)?.label ?? sortBy;
}

export function formatSortDirectionLabel(
  sortBy: IntelligenceSortField,
  sortDir: SortDirection,
): string {
  if (sortBy === "title") {
    return sortDir === "asc" ? "A to Z" : "Z to A";
  }
  if (sortBy === "gsc_position") {
    return sortDir === "asc" ? "best rank first" : "lowest rank first";
  }
  return sortDir === "desc" ? "high to low" : "low to high";
}
