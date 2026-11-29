import { apiGet } from "./client";

export type AdsMatchStatus = "matched" | "unmatched" | "ambiguous" | "blank";

export type AdsProductSortField =
  | "cost"
  | "clicks"
  | "impressions"
  | "conversions"
  | "conversion_value"
  | "roas";

export type AdsSortDirection = "asc" | "desc";

export interface AdsProductObservationRow {
  merchant_id: string;
  product_item_id: string;
  raw_product_item_id: string | null;
  normalized_sku: string | null;
  product_language: string;
  raw_product_language: string | null;
  product_feed_label: string;
  raw_feed_label: string | null;
  match_status: AdsMatchStatus;
  matched_source_code: string | null;
  source_product_id: number | null;
  canonical_product_id: number | null;
  canonical_title: string | null;
  identity_provenance: string | null;
  explanation: string;
  observation_rows: number;
  impressions: number;
  clicks: number;
  cost_micros: number;
  cost_eur: string;
  ctr: number | null;
  cpc_eur: number | null;
  conversions: string;
  conversions_value: string;
  roas: number | null;
}

export interface AdsProductObservationPage {
  items: AdsProductObservationRow[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface AdsAccountOverview {
  account_code: string;
  customer_id: string;
  display_name: string;
  currency_code: string;
  time_zone: string;
  eligible_source_codes: string[];
  merchant_ids: string[];
  item_id_strategy: "sku";
  source_kind: "google_ads_api" | "synthetic";
  lifecycle_status: "active" | "legacy";
  is_preferred: boolean;
  config_version: number;
  last_import_status: string | null;
  last_import_at: string | null;
  campaign_fact_rows: number;
  product_fact_rows: number;
}

export interface AdsChannelTotals {
  advertising_channel_type: string;
  observation_rows: number;
  impressions: number;
  clicks: number;
  cost_micros: number;
  cost_eur: string;
  ctr: number | null;
  cpc_eur: number | null;
  conversions: string;
  conversions_value: string;
  roas: number | null;
}

export interface AdsMarketCoverage {
  product_language: string;
  product_feed_label: string;
  observation_rows: number;
  clicks: number;
  matched_clicks: number;
  matched_click_share: number | null;
  cost_eur: string;
  matched_cost_eur: string;
  matched_cost_share: number | null;
  conversions_value: string;
  matched_conversions_value: string;
  matched_conversions_value_share: number | null;
}

export interface AdsIdentityCoverage {
  distinct_product_item_ids: number;
  exact_matched_ids: number;
  ambiguous_ids: number;
  ambiguous_skus: string[];
  unmatched_ids: number;
  blank_identifier_rows: number;
  total_clicks: number;
  matched_clicks: number;
  matched_click_share: number | null;
  total_cost_micros: number;
  total_cost_eur: string;
  matched_cost_micros: number;
  matched_cost_eur: string;
  matched_cost_share: number | null;
  total_conversions_value: string;
  matched_conversions_value: string;
  matched_conversions_value_share: number | null;
  by_language_market: AdsMarketCoverage[];
}

export interface AdsSummary {
  account_code: string;
  customer_id: string;
  display_name: string;
  currency_code: string;
  date_from: string;
  date_to: string;
  available_campaign_date_min: string | null;
  available_campaign_date_max: string | null;
  available_product_date_min: string | null;
  available_product_date_max: string | null;
  campaign_rows: number;
  campaign_impressions: number;
  campaign_clicks: number;
  campaign_cost_micros: number;
  campaign_cost_eur: string;
  campaign_ctr: number | null;
  campaign_cpc_eur: number | null;
  campaign_conversions: string;
  campaign_conversions_value: string;
  campaign_roas: number | null;
  channel_breakdown: AdsChannelTotals[];
  product_rows: number;
  product_impressions: number;
  product_clicks: number;
  product_cost_micros: number;
  product_cost_eur: string;
  product_conversions: string;
  product_conversions_value: string;
  non_search_campaign_cost_eur: string;
  product_cost_share_of_non_search: number | null;
  residual_campaign_cost_eur?: string;
  identity_coverage: AdsIdentityCoverage;
  limitations: string[];
}

export interface AdsCampaignRow {
  campaign_id: string;
  campaign_name: string;
  campaign_status: string;
  advertising_channel_type: string;
  observation_rows: number;
  impressions: number;
  clicks: number;
  cost_micros: number;
  cost_eur: string;
  ctr: number | null;
  cpc_eur: number | null;
  conversions: string;
  conversions_value: string;
  roas: number | null;
}

export interface AdsImportRun {
  id: number;
  account_code: string;
  display_name: string;
  report_type: "campaign" | "product" | "all";
  report_definition: string;
  date_start: string;
  date_end: string;
  currency_code: string;
  status: string;
  records_total: number;
  records_created: number;
  records_updated: number;
  records_unchanged: number;
  records_removed: number;
  error_summary: string | null;
  started_at: string;
  finished_at: string | null;
}

export async function fetchAdsAccounts(
  signal?: AbortSignal,
): Promise<AdsAccountOverview[]> {
  const res = await apiGet<AdsAccountOverview[]>("/api/v1/ads/accounts", {
    signal,
  });
  return res.data;
}

export async function fetchAdsSummary(
  params: { accountCode: string; dateFrom: string; dateTo: string },
  signal?: AbortSignal,
): Promise<AdsSummary> {
  const qs = new URLSearchParams({
    account_code: params.accountCode,
    date_from: params.dateFrom,
    date_to: params.dateTo,
  });
  const res = await apiGet<AdsSummary>(`/api/v1/ads/summary?${qs.toString()}`, {
    signal,
  });
  return res.data;
}

export async function fetchAdsCampaigns(
  params: { accountCode: string; dateFrom: string; dateTo: string },
  signal?: AbortSignal,
): Promise<AdsCampaignRow[]> {
  const qs = new URLSearchParams({
    account_code: params.accountCode,
    date_from: params.dateFrom,
    date_to: params.dateTo,
  });
  const res = await apiGet<AdsCampaignRow[]>(
    `/api/v1/ads/campaigns?${qs.toString()}`,
    { signal },
  );
  return res.data;
}

export async function fetchAdsProducts(
  params: {
    accountCode: string;
    dateFrom: string;
    dateTo: string;
    matchStatus?: AdsMatchStatus | "";
    productLanguage?: string;
    productFeedLabel?: string;
    q?: string;
    sortBy?: AdsProductSortField;
    sortDir?: AdsSortDirection;
    page: number;
    pageSize: number;
  },
  signal?: AbortSignal,
): Promise<AdsProductObservationPage> {
  const qs = new URLSearchParams({
    account_code: params.accountCode,
    date_from: params.dateFrom,
    date_to: params.dateTo,
    page: String(params.page),
    page_size: String(params.pageSize),
  });
  if (params.matchStatus) {
    qs.set("match_status", params.matchStatus);
  }
  if (params.productLanguage && params.productLanguage.trim()) {
    qs.set("product_language", params.productLanguage.trim());
  }
  if (params.productFeedLabel && params.productFeedLabel.trim()) {
    qs.set("product_feed_label", params.productFeedLabel.trim());
  }
  if (params.q && params.q.trim()) {
    qs.set("q", params.q.trim());
  }
  if (params.sortBy) {
    qs.set("sort_by", params.sortBy);
  }
  if (params.sortDir) {
    qs.set("sort_dir", params.sortDir);
  }
  const res = await apiGet<AdsProductObservationPage>(
    `/api/v1/ads/products?${qs.toString()}`,
    { signal },
  );
  return res.data;
}

export async function fetchAdsImports(
  accountCode?: string,
  signal?: AbortSignal,
): Promise<AdsImportRun[]> {
  const qs = new URLSearchParams();
  if (accountCode) qs.set("account_code", accountCode);
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  const res = await apiGet<AdsImportRun[]>(`/api/v1/ads/imports${suffix}`, {
    signal,
  });
  return res.data;
}
