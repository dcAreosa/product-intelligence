import { useQuery } from "@tanstack/react-query";
import {
  type AssortmentScope,
  type IntelligenceSortField,
  type SortDirection,
  fetchUnifiedProductDetail,
  fetchUnifiedProductPerformance,
  fetchUnifiedProducts,
} from "../api/intelligence";
import {
  type ProductStatus,
  type StockStatus,
  fetchProducts,
} from "../api/products";
import { pipQueryKeys } from "./queryKeys";
import { QUERY_POLICIES, resolveAnalyticalWindowPolicy } from "./queryPolicies";

export interface UseUnifiedProductsParams {
  sourceCode: string | null;
  dateFrom: string;
  dateTo: string;
  ga4PropertyCode?: string | null;
  adsAccountCode?: string | null;
  q?: string;
  externalCategoryId?: string | null;
  category?: string | null;
  status?: string | null;
  stockStatus?: string | null;
  assortmentScope?: AssortmentScope;
  metricFilters?: string[];
  sortBy: IntelligenceSortField;
  sortDir: SortDirection;
  page: number;
  pageSize: number;
  enabled?: boolean;
}

export interface UnifiedProductsPlaceholderScope {
  sourceCode: string;
  dateFrom: string;
  dateTo: string;
  ga4PropertyCode?: string | null;
  adsAccountCode?: string | null;
}

/**
 * Preserve previous rows only during same-store, same-property, same-window
 * sort/filter/page transitions so old date-window or cross-scope observations
 * are never presented as current results.
 */
export function selectUnifiedProductsPlaceholderData<T>(
  previousData: T | undefined,
  previousQueryKey: readonly unknown[] | undefined,
  nextScope: UnifiedProductsPlaceholderScope,
): T | undefined {
  if (!previousData || !previousQueryKey) return undefined;
  if (
    previousQueryKey[0] !== "pip" ||
    previousQueryKey[1] !== "intelligence" ||
    previousQueryKey[2] !== "products"
  ) {
    return undefined;
  }
  const prevParams = previousQueryKey[3] as
    Partial<UnifiedProductsPlaceholderScope> | undefined;
  if (!prevParams || typeof prevParams !== "object") return undefined;
  return prevParams.sourceCode === nextScope.sourceCode &&
    prevParams.dateFrom === nextScope.dateFrom &&
    prevParams.dateTo === nextScope.dateTo &&
    (prevParams.ga4PropertyCode ?? null) ===
      (nextScope.ga4PropertyCode ?? null) &&
    (prevParams.adsAccountCode ?? null) === (nextScope.adsAccountCode ?? null)
    ? previousData
    : undefined;
}

/**
 * Selected-store unified product discovery query (GET /api/v1/intelligence/products).
 * Scope-sensitive key + AbortSignal cancellation + window-tier staleness policy.
 */
export function useUnifiedProductsQuery(params: UseUnifiedProductsParams) {
  const windowPolicy = resolveAnalyticalWindowPolicy(params.dateTo);
  const sourceCode = params.sourceCode ?? "";
  const enabled = Boolean(sourceCode) && (params.enabled ?? true);

  return useQuery({
    queryKey: pipQueryKeys.intelligence.products({
      sourceCode,
      dateFrom: params.dateFrom,
      dateTo: params.dateTo,
      ga4PropertyCode: params.ga4PropertyCode ?? null,
      adsAccountCode: params.adsAccountCode ?? null,
      q: params.q?.trim() ?? "",
      externalCategoryId: params.externalCategoryId ?? null,
      category: params.category ?? null,
      status: params.status ?? null,
      stockStatus: params.stockStatus ?? null,
      assortmentScope: params.assortmentScope ?? "all_catalogue",
      metricFilters: params.metricFilters ?? [],
      sortBy: params.sortBy,
      sortDir: params.sortDir,
      page: params.page,
      pageSize: params.pageSize,
    }),
    queryFn: ({ signal }) =>
      fetchUnifiedProducts(
        {
          sourceCode,
          dateFrom: params.dateFrom,
          dateTo: params.dateTo,
          ga4PropertyCode: params.ga4PropertyCode ?? undefined,
          adsAccountCode: params.adsAccountCode ?? undefined,
          q: params.q?.trim() || undefined,
          externalCategoryId: params.externalCategoryId ?? undefined,
          category: params.category ?? undefined,
          status: params.status ?? undefined,
          stockStatus: params.stockStatus ?? undefined,
          assortmentScope: params.assortmentScope,
          metricFilters: params.metricFilters,
          sortBy: params.sortBy,
          sortDir: params.sortDir,
          page: params.page,
          pageSize: params.pageSize,
        },
        signal,
      ),
    enabled,
    placeholderData: (previousData, previousQuery) =>
      selectUnifiedProductsPlaceholderData(
        previousData,
        previousQuery?.queryKey,
        {
          sourceCode,
          dateFrom: params.dateFrom,
          dateTo: params.dateTo,
          ga4PropertyCode: params.ga4PropertyCode ?? null,
          adsAccountCode: params.adsAccountCode ?? null,
        },
      ),
    staleTime: windowPolicy.staleTime,
    gcTime: windowPolicy.gcTime,
  });
}

export interface UseAllStoresCatalogParams {
  q?: string;
  status?: string | null;
  stockStatus?: string | null;
  page: number;
  pageSize: number;
  enabled?: boolean;
}

const VALID_PRODUCT_STATUSES = new Set<ProductStatus>([
  "publish",
  "draft",
  "private",
  "archived",
]);
const VALID_STOCK_STATUSES = new Set<StockStatus>([
  "instock",
  "outofstock",
  "onbackorder",
]);

/**
 * Cross-store catalog discovery query (GET /api/v1/products without source_code filter).
 * Strictly catalog snapshot attributes; never aggregates telemetry or mixes currencies.
 */
export function useAllStoresCatalogQuery(params: UseAllStoresCatalogParams) {
  const status: ProductStatus | "" =
    params.status && VALID_PRODUCT_STATUSES.has(params.status as ProductStatus)
      ? (params.status as ProductStatus)
      : "";
  const stockStatus: StockStatus | "" =
    params.stockStatus &&
    VALID_STOCK_STATUSES.has(params.stockStatus as StockStatus)
      ? (params.stockStatus as StockStatus)
      : "";

  return useQuery({
    queryKey: pipQueryKeys.catalog.products({
      sourceCode: null,
      q: params.q?.trim() ?? "",
      status: status || null,
      stockStatus: stockStatus || null,
      page: params.page,
      pageSize: params.pageSize,
    }),
    queryFn: ({ signal }) =>
      fetchProducts(
        {
          page: params.page,
          pageSize: params.pageSize,
          q: params.q?.trim() ?? "",
          status,
          sourceCode: "",
          stockStatus,
        },
        signal,
      ),
    enabled: params.enabled ?? true,
    staleTime: QUERY_POLICIES.recentWindow.staleTime,
    gcTime: QUERY_POLICIES.recentWindow.gcTime,
  });
}

export function useUnifiedProductDetailQuery(params: {
  canonicalProductId: number | null;
  sourceCode: string | null;
  enabled?: boolean;
}) {
  const canonicalProductId = params.canonicalProductId ?? 0;
  const sourceCode = params.sourceCode ?? "";
  const enabled =
    canonicalProductId > 0 && Boolean(sourceCode) && (params.enabled ?? true);

  return useQuery({
    queryKey: pipQueryKeys.intelligence.productDetail({
      canonicalProductId,
      sourceCode,
    }),
    queryFn: ({ signal }) =>
      fetchUnifiedProductDetail({ canonicalProductId, sourceCode }, signal),
    enabled,
    staleTime: QUERY_POLICIES.contextMetadata.staleTime,
    gcTime: QUERY_POLICIES.contextMetadata.gcTime,
  });
}

export function useUnifiedProductPerformanceQuery(params: {
  canonicalProductId: number | null;
  sourceCode: string | null;
  sourceProductId?: number | null;
  dateFrom: string;
  dateTo: string;
  ga4PropertyCode?: string | null;
  adsAccountCode?: string | null;
  enabled?: boolean;
}) {
  const windowPolicy = resolveAnalyticalWindowPolicy(params.dateTo);
  const canonicalProductId = params.canonicalProductId ?? 0;
  const sourceCode = params.sourceCode ?? "";
  const enabled =
    canonicalProductId > 0 && Boolean(sourceCode) && (params.enabled ?? true);

  return useQuery({
    queryKey: pipQueryKeys.intelligence.productPerformance({
      canonicalProductId,
      sourceCode,
      sourceProductId: params.sourceProductId ?? null,
      dateFrom: params.dateFrom,
      dateTo: params.dateTo,
      ga4PropertyCode: params.ga4PropertyCode ?? null,
      adsAccountCode: params.adsAccountCode ?? null,
    }),
    queryFn: ({ signal }) =>
      fetchUnifiedProductPerformance(
        {
          canonicalProductId,
          sourceCode,
          sourceProductId: params.sourceProductId ?? null,
          ga4PropertyCode: params.ga4PropertyCode ?? undefined,
          adsAccountCode: params.adsAccountCode ?? undefined,
          dateFrom: params.dateFrom,
          dateTo: params.dateTo,
        },
        signal,
      ),
    enabled,
    staleTime: windowPolicy.staleTime,
    gcTime: windowPolicy.gcTime,
  });
}
