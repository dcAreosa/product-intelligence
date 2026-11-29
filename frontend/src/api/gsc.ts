import { apiGet } from "./client";

export type GscUrlClassification =
  | "matched_product"
  | "unmatched_potential_product"
  | "ambiguous"
  | "recognized_non_product"
  | "other_unresolved";

export type GscProductSortField =
  "clicks" | "impressions" | "ctr" | "position" | "title";

export type GscPageSortField =
  "clicks" | "impressions" | "ctr" | "position" | "url";

export type SortDirection = "asc" | "desc";

export interface GscProperty {
  property_code: string;
  display_name: string;
  site_url: string;
  canonical_hosts: string[];
  snapshot_hosts: string[];
  eligible_source_codes: string[];
  search_type: string;
  source_kind: string;
  last_import_status: "running" | "succeeded" | "failed" | null;
  last_import_at: string | null;
  total_fact_rows: number;
}

export interface GscBucketTotals {
  classification: GscUrlClassification;
  distinct_urls: number;
  observation_rows: number;
  clicks: number;
  impressions: number;
  ctr: number | null;
  avg_position: number | null;
  click_share: number | null;
  impression_share: number | null;
}

export interface GscDailyMetricPoint {
  report_date: string;
  observation_rows: number;
  distinct_urls: number;
  clicks: number;
  impressions: number;
  ctr: number | null;
  avg_position: number | null;
}

export interface GscQualitySummary {
  last_import_at: string | null;
  latest_data_date: string | null;
  data_state: string;
  pagination_complete: boolean;
  completeness_note: string;
}

export interface GscSummary {
  property_code: string;
  display_name: string;
  site_url: string;
  search_type: string;
  date_from: string;
  date_to: string;
  total_observation_rows: number;
  distinct_raw_urls: number;
  distinct_normalized_paths: number;
  total_clicks: number;
  total_impressions: number;
  ctr: number | null;
  avg_position: number | null;
  matched_url_count: number;
  matched_clicks: number;
  matched_impressions: number;
  matched_click_share: number | null;
  matched_impression_share: number | null;
  classification_breakdown: GscBucketTotals[];
  daily_trend: GscDailyMetricPoint[];
  quality: GscQualitySummary;
}

export interface GscProductPerformanceRow {
  canonical_product_id: number;
  canonical_title: string;
  matched_sources: string[];
  matched_skus: string[];
  matched_languages: string[];
  translated_languages: string[];
  fallback_languages: string[];
  matched_urls: string[];
  clicks: number;
  impressions: number;
  ctr: number | null;
  avg_position: number | null;
  observation_rows: number;
}

export interface GscProductPerformancePage {
  items: GscProductPerformanceRow[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface GscPageObservationRow {
  raw_page_url: string;
  normalized_path: string;
  classification: GscUrlClassification;
  match_kind: string | null;
  source_product_id: number | null;
  canonical_product_id: number | null;
  canonical_title: string | null;
  sku: string | null;
  language_code: string | null;
  provenance: string | null;
  rule: string;
  explanation: string;
  clicks: number;
  impressions: number;
  ctr: number | null;
  avg_position: number | null;
  observation_rows: number;
}

export interface GscPageObservationPage {
  items: GscPageObservationRow[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface GscImportRun {
  id: number;
  property_code: string;
  display_name: string;
  report_definition: string;
  fixture_name: string;
  date_start: string;
  date_end: string;
  search_type: string;
  data_state: string;
  status: "running" | "succeeded" | "failed";
  records_total: number;
  records_created: number;
  records_updated: number;
  records_unchanged: number;
  records_removed: number;
  quality_metadata: Record<string, unknown>;
  error_summary: string | null;
  started_at: string;
  finished_at: string | null;
}

export async function fetchGscProperties(
  signal?: AbortSignal,
): Promise<GscProperty[]> {
  const res = await apiGet<GscProperty[]>("/api/v1/gsc/properties", { signal });
  return res.data;
}

export async function fetchGscSummary(
  params: {
    propertyCode: string;
    dateFrom: string;
    dateTo: string;
  },
  signal?: AbortSignal,
): Promise<GscSummary> {
  const qs = new URLSearchParams({
    property_code: params.propertyCode,
    date_from: params.dateFrom,
    date_to: params.dateTo,
  });
  const res = await apiGet<GscSummary>(`/api/v1/gsc/summary?${qs.toString()}`, {
    signal,
  });
  return res.data;
}

export async function fetchGscProducts(
  params: {
    propertyCode: string;
    dateFrom: string;
    dateTo: string;
    page: number;
    pageSize: number;
    sortBy: GscProductSortField;
    sortDir: SortDirection;
    q?: string;
  },
  signal?: AbortSignal,
): Promise<GscProductPerformancePage> {
  const qs = new URLSearchParams({
    property_code: params.propertyCode,
    date_from: params.dateFrom,
    date_to: params.dateTo,
    page: String(params.page),
    page_size: String(params.pageSize),
    sort_by: params.sortBy,
    sort_dir: params.sortDir,
  });
  if (params.q && params.q.trim() !== "") {
    qs.set("q", params.q.trim());
  }
  const res = await apiGet<GscProductPerformancePage>(
    `/api/v1/gsc/products?${qs.toString()}`,
    { signal },
  );
  return res.data;
}

export async function fetchGscPages(
  params: {
    propertyCode: string;
    dateFrom: string;
    dateTo: string;
    classification?: GscUrlClassification | "";
    page: number;
    pageSize: number;
    sortBy?: GscPageSortField;
    sortDir?: SortDirection;
    q?: string;
  },
  signal?: AbortSignal,
): Promise<GscPageObservationPage> {
  const qs = new URLSearchParams({
    property_code: params.propertyCode,
    date_from: params.dateFrom,
    date_to: params.dateTo,
    page: String(params.page),
    page_size: String(params.pageSize),
  });
  if (params.classification) {
    qs.set("classification", params.classification);
  }
  if (params.sortBy) {
    qs.set("sort_by", params.sortBy);
  }
  if (params.sortDir) {
    qs.set("sort_dir", params.sortDir);
  }
  if (params.q && params.q.trim() !== "") {
    qs.set("q", params.q.trim());
  }
  const res = await apiGet<GscPageObservationPage>(
    `/api/v1/gsc/pages?${qs.toString()}`,
    { signal },
  );
  return res.data;
}

export async function fetchGscImports(
  propertyCode?: string,
  signal?: AbortSignal,
): Promise<GscImportRun[]> {
  const qs = new URLSearchParams({ limit: "10" });
  if (propertyCode) {
    qs.set("property_code", propertyCode);
  }
  const res = await apiGet<GscImportRun[]>(
    `/api/v1/gsc/imports?${qs.toString()}`,
    { signal },
  );
  return res.data;
}
