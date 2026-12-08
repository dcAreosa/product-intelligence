import { decodeHtmlEntities } from "../domain/analyticalFormat";
import type { PriceTaxBasis } from "../domain/priceTaxBasis";
import { apiGet, apiPost } from "./client";

export type { PriceTaxBasis };

export type CategoryHierarchyStatus =
  | "unknown"
  | "root"
  | "resolved"
  | "unresolved_parent"
  | "cycle_detected"
  | "self_parent";

export type SourceAvailabilityState =
  | "not_configured"
  | "never_imported"
  | "import_failed_or_incomplete"
  | "no_observations_in_window"
  | "observations_unmatched"
  | "matched_available";

export type AssortmentScope =
  "all_catalogue" | "in_stock_now" | "observed_in_period";

export type ExplorerFilterOperator = "gte" | "lte" | "has_value" | "no_value";

export type IntelligenceSortField =
  | "gsc_clicks"
  | "gsc_impressions"
  | "gsc_ctr"
  | "gsc_position"
  | "ga4_items_viewed"
  | "ga4_items_added_to_cart"
  | "ga4_items_purchased"
  | "ga4_item_revenue"
  | "ads_impressions"
  | "ads_cost"
  | "ads_clicks"
  | "ads_conversions"
  | "ads_conversion_value"
  | "ads_roas"
  | "ads_cpc"
  | "ads_ctr"
  | "stock_quantity"
  | "title"
  | "price";

export type SortDirection = "asc" | "desc";

export interface SourceAvailability {
  state: SourceAvailabilityState;
  source_kind: string | null;
  property_code: string | null;
  last_import_at: string | null;
  last_import_status: string | null;
  latest_data_date: string | null;
  note: string;
  external_property_id?: string | null;
  lifecycle_status?: string | null;
  is_preferred?: boolean | null;
}

export interface IntelligenceSourceOption {
  code: string;
  name: string;
  source_type: string;
  product_count: number;
  last_import_at: string | null;
  price_tax_basis?: PriceTaxBasis;
  price_tax_basis_provenance?: string | null;
  price_tax_basis_verified_at?: string | null;
}

export interface CoverageDateInterval {
  start: string;
  end: string;
}

export interface IntelligencePropertyOption {
  property_code: string;
  display_name: string;
  source_kind: string;
  eligible_source_codes: string[];
  currency_code?: string | null;
  site_url?: string | null;
  ga4_property_id?: string | null;
  lifecycle_status?: string | null;
  is_preferred?: boolean;
  reporting_timezone?: string | null;
  coverage_start_date?: string | null;
  coverage_end_date?: string | null;
  coverage_intervals?: CoverageDateInterval[];
  max_observed_fact_date?: string | null;
  last_succeeded_import_at?: string | null;
}

export interface CategoryOption {
  external_category_id: string;
  name: string;
  slug: string | null;
  product_count: number | null;
  is_authoritative_id: boolean;
  parent_external_category_id?: string | null;
  hierarchy_path?: string | null;
  hierarchy_status?: CategoryHierarchyStatus;
  depth?: number | null;
}

export function normalizeCategoryOptions(
  options: CategoryOption[] | undefined,
  fallbackNames: string[] | undefined,
): CategoryOption[] {
  if (options && options.length > 0) {
    return options;
  }
  return (fallbackNames ?? []).map((name) => ({
    external_category_id: "",
    name,
    slug: null,
    product_count: null,
    is_authoritative_id: false,
    parent_external_category_id: null,
    hierarchy_path: null,
    hierarchy_status: "unknown",
    depth: null,
  }));
}

export function categoryOptionKey(opt: CategoryOption): string {
  return opt.external_category_id ? `id:${opt.external_category_id}` : opt.name;
}

export function getCategoryPrimaryDisplayText(opt: CategoryOption): string {
  const raw = opt.hierarchy_path ?? opt.name;
  return decodeHtmlEntities(raw);
}

export function findDuplicateCategoryNames(
  options: readonly CategoryOption[],
): Set<string> {
  const counts = new Map<string, number>();
  for (const opt of options) {
    const key = getCategoryPrimaryDisplayText(opt).trim().toLowerCase();
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  const duplicates = new Set<string>();
  for (const [key, count] of counts.entries()) {
    if (count > 1) duplicates.add(key);
  }
  return duplicates;
}

export function formatCategoryDisplayLabel(
  opt: CategoryOption,
  duplicateDisplayTexts?: ReadonlySet<string>,
): string {
  const displayText = getCategoryPrimaryDisplayText(opt);
  const needsDisambiguation =
    duplicateDisplayTexts !== undefined &&
    duplicateDisplayTexts.has(displayText.trim().toLowerCase());
  if (
    needsDisambiguation &&
    opt.is_authoritative_id &&
    opt.external_category_id
  ) {
    const slugPart = opt.slug ?? `id:${opt.external_category_id}`;
    return `${displayText} (${slugPart} · #${opt.external_category_id})`;
  }
  return displayText;
}

export function formatCategoryOptionLabel(
  opt: CategoryOption,
  duplicateDisplayTexts?: ReadonlySet<string>,
): string {
  const displayText = getCategoryPrimaryDisplayText(opt);
  const needsDisambiguation =
    duplicateDisplayTexts === undefined
      ? !opt.hierarchy_path
      : duplicateDisplayTexts.has(displayText.trim().toLowerCase());
  if (
    needsDisambiguation &&
    opt.is_authoritative_id &&
    opt.external_category_id
  ) {
    const slugPart = opt.slug ?? `id:${opt.external_category_id}`;
    const countPart =
      opt.product_count !== null ? ` · ${opt.product_count}` : "";
    return `${displayText} (${slugPart} · #${opt.external_category_id}${countPart})`;
  }
  return opt.product_count !== null
    ? `${displayText} (${opt.product_count})`
    : displayText;
}

export function resolveCategoryFilterPayload(selectedKey: string): {
  external_category_id: string | null;
  category_name: string | null;
} {
  if (!selectedKey) {
    return { external_category_id: null, category_name: null };
  }
  if (selectedKey.startsWith("id:")) {
    return {
      external_category_id: selectedKey.slice(3),
      category_name: null,
    };
  }
  return { external_category_id: null, category_name: selectedKey };
}

export interface IntelligenceContext {
  sources: IntelligenceSourceOption[];
  gsc_properties: IntelligencePropertyOption[];
  ga4_properties: IntelligencePropertyOption[];
  categories: string[];
  category_options?: CategoryOption[];
  ads_accounts?: IntelligencePropertyOption[];
}

export interface UnifiedProductListItem {
  canonical_product_id: number;
  canonical_title: string;
  canonical_slug: string;
  confirmed_member_count: number;
  source_product_id: number;
  source_code: string;
  source_name: string;
  external_id: string;
  sku: string | null;
  category_name: string | null;
  status: string;
  stock_status: string;
  stock_quantity: number | null;
  price_amount: string | null;
  currency: string;
  permalink: string | null;
  last_seen_at: string;
  source_modified_at: string | null;
  gsc_clicks: number | null;
  gsc_impressions: number | null;
  gsc_ctr: number | null;
  gsc_avg_position: number | null;
  gsc_availability: SourceAvailabilityState;
  ga4_items_viewed: number | null;
  ga4_items_added_to_cart?: number | null;
  ga4_items_purchased: number | null;
  ga4_item_revenue: string | null;
  ga4_source_kind: string | null;
  ga4_availability: SourceAvailabilityState;
  ads_impressions?: number | null;
  ads_clicks?: number | null;
  ads_cost?: string | null;
  ads_conversions?: string | null;
  ads_conversion_value?: string | null;
  ads_ctr?: number | null;
  ads_cpc?: number | null;
  ads_roas?: number | null;
  ads_availability?: SourceAvailabilityState;
  primary_image_url?: string | null;
  primary_thumbnail_url?: string | null;
  primary_image_alt?: string | null;
  primary_image_external_id?: string | null;
  price_tax_basis?: PriceTaxBasis;
  price_tax_basis_provenance?: string | null;
  price_tax_basis_verified_at?: string | null;
}

export interface SourceFreshness {
  catalog_last_import_at: string | null;
  catalog_latest_source_modified_at: string | null;
  catalog_last_run_mode: string | null;
  localization_snapshot_id: string | null;
  localization_snapshot_mode: string | null;
  localization_last_sync_at: string | null;
  gsc_last_import_at: string | null;
  gsc_latest_data_date: string | null;
  ga4_last_import_at: string | null;
  ga4_latest_data_date: string | null;
  is_historical_commercial_context: boolean;
  freshness_note: string;
  ads_last_import_at?: string | null;
  ads_latest_data_date?: string | null;
}

export interface ImportCompleteness {
  catalog_complete_scan: boolean | null;
  localization_primary_validated: number | null;
  gsc_pagination_complete: boolean | null;
  gsc_data_state: string | null;
  ga4_data_loss_from_other_row: boolean;
  ga4_subject_to_thresholding: boolean;
  ga4_has_sampling: boolean;
  ga4_truncation_reasons: string[];
  ads_import_status?: string | null;
  ads_campaign_vs_product_cost_note?: string | null;
}

export interface IdentityCoverage {
  gsc_matched_click_share: number | null;
  gsc_matched_impression_share: number | null;
  gsc_ambiguous_url_count: number;
  gsc_unmatched_product_url_count: number;
  gsc_fallback_only_language_count: number;
  ga4_view_coverage: number | null;
  ga4_cart_coverage: number | null;
  ga4_purchase_coverage: number | null;
  ga4_revenue_coverage: number | null;
  ga4_ambiguous_item_count: number;
  ga4_unmatched_item_count: number;
  ads_matched_click_share?: number | null;
  ads_matched_cost_share?: number | null;
  ads_matched_conv_value_share?: number | null;
  ads_distinct_item_count?: number;
  ads_matched_item_count?: number;
  ads_ambiguous_item_count?: number;
  ads_unmatched_item_count?: number;
  ads_blank_row_count?: number;
}

export interface AnalyticalQuality {
  freshness: SourceFreshness;
  completeness: ImportCompleteness;
  identity_coverage: IdentityCoverage;
  ambiguous_identities_present: boolean;
  ambiguous_identity_notes: string[];
  ga4_purchase_tracking_observed: boolean | null;
  ga4_property_id: string | null;
  ga4_lifecycle_status: string | null;
  currency_compatible: boolean;
  catalog_currency: string;
  ga4_currency: string | null;
  grain_limitations: string[];
  insufficient_evidence_reasons: string[];
  warnings: string[];
  ads_account_code?: string | null;
  ads_customer_id?: string | null;
  ads_currency?: string | null;
  ads_currency_compatible?: boolean;
  ads_time_zone?: string | null;
}

export interface UnifiedProductListPage {
  items: UnifiedProductListItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
  source_code: string;
  gsc_availability: SourceAvailability;
  ga4_availability: SourceAvailability;
  quality?: AnalyticalQuality | null;
  ads_availability?: SourceAvailability | null;
}

export interface SourceProductMember {
  source_product_id: number;
  source_code: string;
  source_name: string;
  external_id: string;
  sku: string | null;
  title: string;
  category_name: string | null;
  status: string;
  stock_status: string;
  stock_quantity: number | null;
  price_amount: string | null;
  regular_price_amount: string | null;
  sale_price_amount: string | null;
  currency: string;
  language_code: string | null;
  permalink: string | null;
  is_active: boolean;
  last_seen_at: string;
  source_modified_at: string | null;
  primary_image_url?: string | null;
  primary_thumbnail_url?: string | null;
  primary_image_alt?: string | null;
  primary_image_external_id?: string | null;
  price_tax_basis?: PriceTaxBasis;
  price_tax_basis_provenance?: string | null;
  price_tax_basis_verified_at?: string | null;
}

export interface LocalizedProductUrl {
  source_product_id: number;
  language_code: string;
  normalized_path: string;
  reference_url: string;
  match_kind: string;
  verification_method: string;
  provenance: string;
  is_active: boolean;
}

export interface UnifiedProductDetail {
  canonical_product_id: number;
  canonical_title: string;
  canonical_slug: string;
  selected_source_code: string;
  selected_member: SourceProductMember;
  confirmed_members: SourceProductMember[];
  localized_urls: LocalizedProductUrl[];
  catalog_last_import_at: string | null;
  catalog_freshness_note: string;
  categories?: string[];
  category_options?: CategoryOption[];
}

export interface ProductGscDailyPoint {
  report_date: string;
  clicks: number;
  impressions: number;
  ctr: number | null;
  avg_position: number | null;
}

export interface ProductGscLanguageRow {
  language_code: string;
  is_fallback_only: boolean;
  has_genuine_translation: boolean;
  has_display_fallback: boolean;
  clicks: number;
  impressions: number;
  ctr: number | null;
  avg_position: number | null;
  url_count: number;
}

export interface ProductGscUrlRow {
  raw_page_url: string;
  normalized_path: string;
  language_code: string | null;
  match_kind: string;
  rule: string;
  provenance: string | null;
  clicks: number;
  impressions: number;
  ctr: number | null;
  avg_position: number | null;
}

export interface ProductGa4DailyPoint {
  report_date: string;
  items_viewed: number;
  items_added_to_cart: number;
  items_purchased: number | null;
  item_revenue: string | null;
}

export interface ProductAdsDailyPoint {
  report_date: string;
  impressions: number;
  clicks: number;
  cost: string | null;
  conversions: string;
  conversion_value: string | null;
}

export interface ProductAdsFeedRow {
  merchant_id: string;
  product_language: string;
  product_feed_label: string;
  impressions: number;
  clicks: number;
  cost: string | null;
  conversions: string;
  conversion_value: string | null;
  ctr: number | null;
  cpc: number | null;
  roas: number | null;
}

export interface ProductAdsPerformance {
  availability: SourceAvailability;
  currency_code: string | null;
  time_zone: string | null;
  impressions: number | null;
  clicks: number | null;
  cost: string | null;
  conversions: string | null;
  conversion_value: string | null;
  ctr: number | null;
  cpc: number | null;
  roas: number | null;
  daily_trend: ProductAdsDailyPoint[];
  feed_breakdown: ProductAdsFeedRow[];
  matched_skus: string[];
  ambiguous_skus?: string[];
}

export interface UnifiedProductPerformance {
  canonical_product_id: number;
  source_code: string;
  source_product_id: number | null;
  scope_kind: "source_product" | "canonical_group";
  date_from: string;
  date_to: string;
  gsc: {
    availability: SourceAvailability;
    clicks: number | null;
    impressions: number | null;
    ctr: number | null;
    avg_position: number | null;
    daily_trend: ProductGscDailyPoint[];
    language_breakdown: ProductGscLanguageRow[];
    observed_urls: ProductGscUrlRow[];
  };
  ga4: {
    availability: SourceAvailability;
    is_synthetic: boolean;
    currency_code: string | null;
    items_viewed: number | null;
    items_added_to_cart: number | null;
    items_purchased: number | null;
    item_revenue: string | null;
    daily_trend: ProductGa4DailyPoint[];
  };
  quality?: AnalyticalQuality | null;
  ads?: ProductAdsPerformance | null;
}

export async function fetchIntelligenceContext(
  sourceCode?: string,
  signal?: AbortSignal,
): Promise<IntelligenceContext> {
  const qs = new URLSearchParams();
  if (sourceCode) qs.set("source_code", sourceCode);
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  const res = await apiGet<IntelligenceContext>(
    `/api/v1/intelligence/context${suffix}`,
    {
      signal,
    },
  );
  return res.data;
}

export async function fetchUnifiedProducts(
  params: {
    sourceCode: string;
    ga4PropertyCode?: string;
    adsAccountCode?: string;
    dateFrom: string;
    dateTo: string;
    q?: string;
    category?: string;
    externalCategoryId?: string;
    status?: string;
    stockStatus?: string;
    assortmentScope?: AssortmentScope;
    metricFilters?: string[];
    sortBy: IntelligenceSortField;
    sortDir: SortDirection;
    page: number;
    pageSize: number;
  },
  signal?: AbortSignal,
): Promise<UnifiedProductListPage> {
  const qs = new URLSearchParams({
    source_code: params.sourceCode,
    date_from: params.dateFrom,
    date_to: params.dateTo,
    sort_by: params.sortBy,
    sort_dir: params.sortDir,
    page: String(params.page),
    page_size: String(params.pageSize),
  });
  if (params.ga4PropertyCode)
    qs.set("ga4_property_code", params.ga4PropertyCode);
  if (params.adsAccountCode) qs.set("ads_account_code", params.adsAccountCode);
  if (params.q && params.q.trim()) qs.set("q", params.q.trim());
  if (params.externalCategoryId) {
    qs.set("external_category_id", params.externalCategoryId);
  } else if (params.category) {
    qs.set("category", params.category);
  }
  if (params.status) qs.set("status", params.status);
  if (params.stockStatus) qs.set("stock_status", params.stockStatus);
  if (params.assortmentScope && params.assortmentScope !== "all_catalogue") {
    qs.set("assortment_scope", params.assortmentScope);
  }
  if (params.metricFilters && params.metricFilters.length > 0) {
    for (const token of params.metricFilters) {
      if (token.trim()) qs.append("metric_filter", token.trim());
    }
  }
  const res = await apiGet<UnifiedProductListPage>(
    `/api/v1/intelligence/products?${qs.toString()}`,
    { signal },
  );
  return res.data;
}

export async function fetchUnifiedProductDetail(
  params: {
    canonicalProductId: number;
    sourceCode: string;
  },
  signal?: AbortSignal,
): Promise<UnifiedProductDetail> {
  const qs = new URLSearchParams({ source_code: params.sourceCode });
  const res = await apiGet<UnifiedProductDetail>(
    `/api/v1/intelligence/products/${params.canonicalProductId}?${qs.toString()}`,
    { signal },
  );
  return res.data;
}

export async function fetchUnifiedProductPerformance(
  params: {
    canonicalProductId: number;
    sourceCode: string;
    sourceProductId?: number | null;
    ga4PropertyCode?: string;
    adsAccountCode?: string;
    dateFrom: string;
    dateTo: string;
  },
  signal?: AbortSignal,
): Promise<UnifiedProductPerformance> {
  const qs = new URLSearchParams({
    source_code: params.sourceCode,
    date_from: params.dateFrom,
    date_to: params.dateTo,
  });
  if (params.sourceProductId) {
    qs.set("source_product_id", String(params.sourceProductId));
  }
  if (params.ga4PropertyCode) {
    qs.set("ga4_property_code", params.ga4PropertyCode);
  }
  if (params.adsAccountCode) {
    qs.set("ads_account_code", params.adsAccountCode);
  }
  const res = await apiGet<UnifiedProductPerformance>(
    `/api/v1/intelligence/products/${params.canonicalProductId}/performance?${qs.toString()}`,
    { signal },
  );
  return res.data;
}

export interface ComparisonProductTarget {
  canonical_product_id: number;
  source_product_id?: number | null;
}

export interface MetricRegistryEntry {
  metric_id: string;
  source_system: "woocommerce" | "gsc" | "ga4" | "google_ads";
  display_name: string;
  unit: string;
  aggregation_kind: "point_in_time" | "additive" | "ratio" | "weighted_average";
  zero_vs_missing_rule: string;
  notes: string;
}

export interface ComparisonDelta {
  metric_id: string;
  baseline_value: number | string | null;
  target_value: number | string | null;
  absolute_change: number | string | null;
  relative_change: number | null;
  percentage_point_change?: number | null;
  comparable: boolean;
  non_comparable_reason?: string | null;
}

export interface SourceCoverageWindow {
  source_system: string;
  property_code: string | null;
  time_zone: string;
  requested_from: string;
  requested_to: string;
  requested_days: number;
  imported_min_date: string | null;
  imported_max_date: string | null;
  covered_from: string | null;
  covered_to: string | null;
  covered_days: number;
  uncovered_days: number;
  warning?: string | null;
}

export interface WindowCoverageReport {
  requested_from: string;
  requested_to: string;
  requested_days: number;
  gsc: SourceCoverageWindow;
  ga4: SourceCoverageWindow;
  overlap_from: string | null;
  overlap_to: string | null;
  overlap_days: number;
  timezone_notes: string[];
  warnings: string[];
  ads?: SourceCoverageWindow | null;
}

export interface ComparisonPeriodSlice {
  date_from: string;
  date_to: string;
  metrics: Record<string, number | string | null>;
  gsc_availability: SourceAvailability;
  ga4_availability: SourceAvailability;
  gsc_daily_trend: ProductGscDailyPoint[];
  ga4_daily_trend: ProductGa4DailyPoint[];
  ambiguous_sku_withheld: boolean;
  ambiguous_note: string | null;
  insufficient_evidence_reasons: string[];
  ads_availability?: SourceAvailability | null;
  ads_daily_trend?: ProductAdsDailyPoint[];
  ads_ambiguous_sku_withheld?: boolean;
  ads_ambiguous_note?: string | null;
}

export interface ComparedProductEntry {
  canonical_product_id: number;
  canonical_title: string;
  canonical_slug: string;
  confirmed_member_count: number;
  source_product_id: number | null;
  source_code: string;
  source_name: string;
  scope_kind: "source_product" | "canonical_group";
  external_id: string;
  sku: string | null;
  category_name: string | null;
  status: string;
  stock_status: string;
  stock_quantity: number | null;
  price_amount: string | null;
  regular_price_amount: string | null;
  sale_price_amount: string | null;
  currency: string;
  permalink: string | null;
  source_modified_at: string | null;
  last_seen_at: string;
  localized_url_count: number;
  genuine_translation_languages: string[];
  fallback_only_languages: string[];
  current: ComparisonPeriodSlice;
  previous?: ComparisonPeriodSlice | null;
  period_deltas: ComparisonDelta[];
  reference_deltas: ComparisonDelta[];
  primary_image_url?: string | null;
  primary_thumbnail_url?: string | null;
  primary_image_alt?: string | null;
  primary_image_external_id?: string | null;
  price_tax_basis?: PriceTaxBasis;
  price_tax_basis_provenance?: string | null;
  price_tax_basis_verified_at?: string | null;
}

export interface ProductComparisonResponse {
  source_code: string;
  gsc_property_code: string | null;
  ga4_property_code: string | null;
  date_from: string;
  date_to: string;
  previous_date_from: string | null;
  previous_date_to: string | null;
  selected_metric_ids: string[];
  metric_definitions: MetricRegistryEntry[];
  window_coverage: WindowCoverageReport;
  previous_window_coverage?: WindowCoverageReport | null;
  products: ComparedProductEntry[];
  quality: AnalyticalQuality;
  previous_quality?: AnalyticalQuality | null;
  ads_account_code?: string | null;
}

export interface PeriodComparedProductEntry {
  canonical_product_id: number;
  canonical_title: string;
  canonical_slug: string;
  confirmed_member_count: number;
  source_product_id: number | null;
  source_code: string;
  source_name: string;
  scope_kind: "source_product" | "canonical_group";
  external_id: string;
  sku: string | null;
  category_name: string | null;
  status: string;
  stock_status: string;
  stock_quantity: number | null;
  price_amount: string | null;
  currency: string;
  permalink: string | null;
  source_modified_at: string | null;
  last_seen_at: string;
  genuine_translation_languages: string[];
  fallback_only_languages: string[];
  current: ComparisonPeriodSlice;
  previous: ComparisonPeriodSlice;
  deltas: ComparisonDelta[];
}

export interface PeriodComparisonResponse {
  source_code: string;
  gsc_property_code: string | null;
  ga4_property_code: string | null;
  current_date_from: string;
  current_date_to: string;
  previous_date_from: string;
  previous_date_to: string;
  period_days: number;
  selected_metric_ids: string[];
  metric_definitions: MetricRegistryEntry[];
  current_window_coverage: WindowCoverageReport;
  previous_window_coverage: WindowCoverageReport;
  products: PeriodComparedProductEntry[];
  current_quality: AnalyticalQuality;
  previous_quality: AnalyticalQuality;
  ads_account_code?: string | null;
}

export async function postProductComparison(
  payload: {
    source_code: string;
    targets: ComparisonProductTarget[];
    date_from: string;
    date_to: string;
    gsc_property_code?: string;
    ga4_property_code?: string;
    ads_account_code?: string;
    metric_ids?: string[];
    include_previous_period?: boolean;
  },
  signal?: AbortSignal,
): Promise<ProductComparisonResponse> {
  const res = await apiPost<ProductComparisonResponse>(
    "/api/v1/intelligence/comparisons/products",
    payload,
    { signal },
  );
  return res.data;
}

export async function postPeriodComparison(
  payload: {
    source_code: string;
    targets: ComparisonProductTarget[];
    date_from: string;
    date_to: string;
    gsc_property_code?: string;
    ga4_property_code?: string;
    ads_account_code?: string;
    metric_ids?: string[];
  },
  signal?: AbortSignal,
): Promise<PeriodComparisonResponse> {
  const res = await apiPost<PeriodComparisonResponse>(
    "/api/v1/intelligence/comparisons/periods",
    payload,
    { signal },
  );
  return res.data;
}

export type CohortKind =
  "same_category" | "explicit_products" | "filtered_catalog";

export interface CohortFilterCriteria {
  category_name?: string | null;
  external_category_id?: string | null;
  status?: string | null;
  stock_status?: string | null;
  product_type?: string | null;
  min_price?: string | number | null;
  max_price?: string | number | null;
  is_active?: boolean | null;
  search?: string | null;
}

export interface CohortSelectionSummary {
  cohort_type: CohortKind;
  selected_category: string | null;
  selected_external_category_id?: string | null;
  selected_category_slug?: string | null;
  selected_category_is_authoritative_id?: boolean | null;
  target_available_categories: string[];
  target_available_category_options?: CategoryOption[];
  category_membership_rule?: "exact_assigned";
  category_membership_note?: string | null;
  applied_filters: CohortFilterCriteria;
  exclude_target: boolean;
  target_excluded: boolean;
  eligible_before_exclusion_count: number;
  eligible_cohort_size: number;
  canonical_deduplicated_members_removed: number;
  currency: string;
}

export interface CohortAggregateSummary {
  gsc_clicks: number | null;
  gsc_impressions: number | null;
  gsc_ctr: number | null;
  gsc_avg_position: number | null;
  gsc_observed_products: number;
  ga4_items_viewed: number | null;
  ga4_items_added_to_cart: number | null;
  ga4_items_purchased: number | null;
  ga4_item_revenue: string | null;
  ga4_currency_code: string | null;
  ga4_observed_products: number;
  ga4_ambiguous_withheld_products: number;
  stock_status_counts: Record<string, number>;
  ads_impressions?: number | null;
  ads_clicks?: number | null;
  ads_cost?: string | null;
  ads_conversions?: string | null;
  ads_conversion_value?: string | null;
  ads_ctr?: number | null;
  ads_cpc?: number | null;
  ads_roas?: number | null;
  ads_currency_code?: string | null;
  ads_observed_products?: number;
  ads_ambiguous_withheld_products?: number;
}

export interface MetricDistributionStats {
  metric_id: string;
  display_name: string;
  source_system: "woocommerce" | "gsc" | "ga4" | "google_ads";
  unit: string;
  aggregation_kind: "point_in_time" | "additive" | "ratio" | "weighted_average";
  eligible_count: number;
  observed_count: number;
  missing_or_unmatched_count: number;
  ambiguous_withheld_count: number;
  min_value: number | string | null;
  q25_value: number | string | null;
  median_value: number | string | null;
  q75_value: number | string | null;
  max_value: number | string | null;
  cohort_aggregate_value: number | string | null;
  target_value: number | string | null;
  target_percentile_rank: number | null;
  difference_from_median: ComparisonDelta | null;
  insufficient_evidence: boolean;
  insufficient_evidence_reason?: string | null;
  percentile_method: string;
}

export interface CohortComparisonResponse {
  source_code: string;
  gsc_property_code: string | null;
  ga4_property_code: string | null;
  date_from: string;
  date_to: string;
  selected_metric_ids: string[];
  metric_definitions: MetricRegistryEntry[];
  target: ComparedProductEntry;
  cohort_selection: CohortSelectionSummary;
  cohort_aggregates: CohortAggregateSummary;
  distributions: MetricDistributionStats[];
  gsc_availability: SourceAvailability;
  ga4_availability: SourceAvailability;
  window_coverage: WindowCoverageReport;
  quality: AnalyticalQuality;
  insufficient_evidence_reasons: string[];
  percentile_convention_note: string;
  ads_account_code?: string | null;
  ads_availability?: SourceAvailability | null;
}

export async function postCohortComparison(
  payload: {
    source_code: string;
    target: ComparisonProductTarget;
    cohort_type: CohortKind;
    cohort_targets?: ComparisonProductTarget[];
    filters?: CohortFilterCriteria;
    exclude_target: boolean;
    date_from: string;
    date_to: string;
    gsc_property_code?: string;
    ga4_property_code?: string;
    ads_account_code?: string;
    metric_ids?: string[];
  },
  signal?: AbortSignal,
): Promise<CohortComparisonResponse> {
  const res = await apiPost<CohortComparisonResponse>(
    "/api/v1/intelligence/comparisons/cohort",
    payload,
    { signal },
  );
  return res.data;
}
