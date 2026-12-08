import { apiGet } from "./client";

export type ItemIdStrategy = "external_id" | "sku" | "sku_then_external_id";
export type PropertySourceKind = "synthetic" | "ga4_data_api";
export type PropertyLifecycleStatus = "active" | "legacy";
export type AttributionStatus =
  "matched" | "unmatched" | "ambiguous" | "invalid";
export type ProductSortField =
  | "items_viewed"
  | "items_added_to_cart"
  | "items_purchased"
  | "item_revenue"
  | "title";
export type SortDirection = "asc" | "desc";

export interface AnalyticsProperty {
  property_code: string;
  display_name: string;
  time_zone: string;
  currency_code: string;
  eligible_source_codes: string[];
  item_id_strategy: ItemIdStrategy;
  source_kind: PropertySourceKind;
  config_version: number;
  last_import_status: "running" | "succeeded" | "failed" | null;
  last_import_at: string | null;
  total_fact_rows: number;
  ga4_property_id?: string | null;
  lifecycle_status?: PropertyLifecycleStatus;
  is_preferred?: boolean;
}

export interface MetricTotals {
  items_viewed: number;
  items_added_to_cart: number;
  items_purchased: number;
  item_revenue: string;
}

export interface QualityWarnings {
  data_loss_from_other_row: boolean;
  subject_to_thresholding: boolean;
  has_sampling: boolean;
  data_truncation_reasons: string[];
  zero_purchases_in_window?: boolean;
  measurement_notices?: string[];
}

export interface SupplementaryClassificationSummary {
  configured_rules_count: number;
  distinct_item_ids: number;
  fact_rows: number;
  totals: MetricTotals;
  unclassified_unmatched_distinct_item_ids: number;
  unclassified_unmatched_fact_rows: number;
  unclassified_unmatched_totals: MetricTotals;
}

export interface AnalyticsSummary {
  property_code: string;
  display_name: string;
  currency_code: string;
  time_zone: string;
  date_from: string;
  date_to: string;
  reported_totals: MetricTotals;
  attributed_totals: MetricTotals;
  unattributed_totals: MetricTotals;
  total_fact_rows: number;
  matched_fact_rows: number;
  unmatched_fact_rows: number;
  ambiguous_fact_rows: number;
  invalid_fact_rows: number;
  attributed_observation_coverage: number | null;
  attributed_view_coverage: number | null;
  quality_warnings: QualityWarnings;
  ga4_property_id?: string | null;
  lifecycle_status?: PropertyLifecycleStatus;
  is_preferred?: boolean;
  exact_sku_matched_rows?: number;
  distinct_item_ids?: number;
  matched_distinct_item_ids?: number;
  unmatched_distinct_item_ids?: number;
  ambiguous_distinct_item_ids?: number;
  attributed_cart_coverage?: number | null;
  attributed_purchase_coverage?: number | null;
  attributed_revenue_coverage?: number | null;
  supplementary_classification?: SupplementaryClassificationSummary | null;
}

export interface ProductPerformanceRow {
  canonical_product_id: number;
  canonical_title: string;
  matched_sources: string[];
  matched_skus: string[];
  items_viewed: number;
  items_added_to_cart: number;
  items_purchased: number;
  item_revenue: string;
  fact_row_count: number;
}

export interface ProductPerformancePage {
  items: ProductPerformanceRow[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
  currency_code: string;
}

export interface AttributedItemRow {
  id: number;
  report_date: string;
  item_id: string;
  item_variant: string | null;
  normalized_item_variant: string;
  currency_code: string;
  items_viewed: number;
  items_added_to_cart: number;
  items_purchased: number;
  item_revenue: string;
  attribution_status: AttributionStatus;
  source_product_id: number | null;
  canonical_product_id: number | null;
  canonical_title: string | null;
  source_code: string | null;
  external_id: string | null;
  sku: string | null;
  attribution_rule: string;
  attribution_explanation: string;
  item_classification?: "supplementary_addon" | "unclassified";
  classification_rule_name?: string | null;
  classification_label?: string | null;
  classification_provenance?: string | null;
  observed_parent_sku?: string | null;
  parent_resolution_status?:
    "resolved" | "ambiguous" | "unmatched" | "not_applicable" | null;
  resolved_parent_canonical_id?: number | null;
  resolved_parent_title?: string | null;
}

export interface AttributedItemPage {
  items: AttributedItemRow[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
  currency_code: string;
}

export interface DailyTrendPoint {
  report_date: string;
  reported: MetricTotals;
  attributed: MetricTotals;
}

export interface DailyTrendResponse {
  property_code: string;
  currency_code: string;
  date_from: string;
  date_to: string;
  points: DailyTrendPoint[];
}

export interface AnalyticsImportRun {
  id: number;
  property_code: string;
  display_name: string;
  report_definition: string;
  fixture_name: string;
  currency_code: string;
  date_start: string;
  date_end: string;
  status: "running" | "succeeded" | "failed";
  records_total: number;
  records_created: number;
  records_updated: number;
  records_unchanged: number;
  records_removed: number;
  error_summary: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface AnalyticsImportRunsPage {
  items: AnalyticsImportRun[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export async function fetchAnalyticsProperties(
  signal?: AbortSignal,
): Promise<AnalyticsProperty[]> {
  const { data } = await apiGet<AnalyticsProperty[]>(
    "/api/v1/analytics/properties",
    { signal },
  );
  return data;
}

export async function fetchAnalyticsSummary(
  params: { propertyCode: string; dateFrom: string; dateTo: string },
  signal?: AbortSignal,
): Promise<AnalyticsSummary> {
  const qs = new URLSearchParams({
    property_code: params.propertyCode,
    date_from: params.dateFrom,
    date_to: params.dateTo,
  });
  const { data } = await apiGet<AnalyticsSummary>(
    `/api/v1/analytics/summary?${qs.toString()}`,
    { signal },
  );
  return data;
}

export async function fetchAnalyticsProducts(
  params: {
    propertyCode: string;
    dateFrom: string;
    dateTo: string;
    q?: string;
    sortBy: ProductSortField;
    sortDir: SortDirection;
    page: number;
    pageSize: number;
  },
  signal?: AbortSignal,
): Promise<ProductPerformancePage> {
  const qs = new URLSearchParams({
    property_code: params.propertyCode,
    date_from: params.dateFrom,
    date_to: params.dateTo,
    sort_by: params.sortBy,
    sort_dir: params.sortDir,
    page: String(params.page),
    page_size: String(params.pageSize),
  });
  if (params.q && params.q.trim()) {
    qs.set("q", params.q.trim());
  }
  const { data } = await apiGet<ProductPerformancePage>(
    `/api/v1/analytics/products?${qs.toString()}`,
    { signal },
  );
  return data;
}

export async function fetchAnalyticsItems(
  params: {
    propertyCode: string;
    dateFrom: string;
    dateTo: string;
    status?: AttributionStatus | "";
    itemId?: string;
    page: number;
    pageSize: number;
  },
  signal?: AbortSignal,
): Promise<AttributedItemPage> {
  const qs = new URLSearchParams({
    property_code: params.propertyCode,
    date_from: params.dateFrom,
    date_to: params.dateTo,
    page: String(params.page),
    page_size: String(params.pageSize),
  });
  if (params.status) {
    qs.set("status", params.status);
  }
  if (params.itemId && params.itemId.trim()) {
    qs.set("item_id", params.itemId.trim());
  }
  const { data } = await apiGet<AttributedItemPage>(
    `/api/v1/analytics/items?${qs.toString()}`,
    { signal },
  );
  return data;
}

export async function fetchAnalyticsDaily(
  params: { propertyCode: string; dateFrom: string; dateTo: string },
  signal?: AbortSignal,
): Promise<DailyTrendResponse> {
  const qs = new URLSearchParams({
    property_code: params.propertyCode,
    date_from: params.dateFrom,
    date_to: params.dateTo,
  });
  const { data } = await apiGet<DailyTrendResponse>(
    `/api/v1/analytics/daily?${qs.toString()}`,
    { signal },
  );
  return data;
}

export async function fetchAnalyticsImports(
  params: { propertyCode?: string; page: number; pageSize: number },
  signal?: AbortSignal,
): Promise<AnalyticsImportRunsPage> {
  const qs = new URLSearchParams({
    page: String(params.page),
    page_size: String(params.pageSize),
  });
  if (params.propertyCode) {
    qs.set("property_code", params.propertyCode);
  }
  const { data } = await apiGet<AnalyticsImportRunsPage>(
    `/api/v1/analytics/imports?${qs.toString()}`,
    { signal },
  );
  return data;
}
