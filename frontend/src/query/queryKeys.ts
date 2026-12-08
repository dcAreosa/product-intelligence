import type {
  AssortmentScope,
  IntelligenceSortField,
  SortDirection,
} from "../api/intelligence";

/**
 * Centralized, scope-sensitive TanStack Query keys.
 * Every analytical query key encodes store/property/date scope so switching
 * store or reporting window never leaks cached data across boundaries.
 */
export const pipQueryKeys = {
  all: ["pip"] as const,

  health: {
    all: () => ["pip", "health"] as const,
    live: () => ["pip", "health", "live"] as const,
    ready: () => ["pip", "health", "ready"] as const,
  },

  intelligence: {
    all: () => ["pip", "intelligence"] as const,
    context: (sourceCode?: string | null) =>
      ["pip", "intelligence", "context", sourceCode ?? "__default__"] as const,
    products: (scope: {
      sourceCode: string;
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
      metricFilters?: readonly string[];
      sortBy: IntelligenceSortField;
      sortDir: SortDirection;
      page: number;
      pageSize: number;
    }) => ["pip", "intelligence", "products", scope] as const,
    productDetail: (scope: {
      canonicalProductId: number;
      sourceCode: string;
    }) => ["pip", "intelligence", "product-detail", scope] as const,
    productPerformance: (scope: {
      canonicalProductId: number;
      sourceCode: string;
      sourceProductId?: number | null;
      dateFrom: string;
      dateTo: string;
      ga4PropertyCode?: string | null;
      adsAccountCode?: string | null;
    }) => ["pip", "intelligence", "product-performance", scope] as const,
    compareProducts: (scope: {
      sourceCode: string;
      targets: Array<{
        canonical_product_id: number;
        source_product_id?: number | null;
      }>;
      dateFrom: string;
      dateTo: string;
      gscPropertyCode?: string | null;
      ga4PropertyCode?: string | null;
      adsAccountCode?: string | null;
      includePreviousPeriod?: boolean;
    }) => ["pip", "intelligence", "compare-products", scope] as const,
    comparePeriods: (scope: {
      sourceCode: string;
      targets: Array<{
        canonical_product_id: number;
        source_product_id?: number | null;
      }>;
      dateFrom: string;
      dateTo: string;
      gscPropertyCode?: string | null;
      ga4PropertyCode?: string | null;
      adsAccountCode?: string | null;
    }) => ["pip", "intelligence", "compare-periods", scope] as const,
    compareCohort: (scope: {
      sourceCode: string;
      target: {
        canonical_product_id: number;
        source_product_id?: number | null;
      };
      cohortType: string;
      externalCategoryId?: string | null;
      categoryName?: string | null;
      status?: string | null;
      stockStatus?: string | null;
      cohortTargetIds?: number[];
      excludeTarget: boolean;
      dateFrom: string;
      dateTo: string;
      gscPropertyCode?: string | null;
      ga4PropertyCode?: string | null;
      adsAccountCode?: string | null;
    }) => ["pip", "intelligence", "compare-cohort", scope] as const,
  },

  catalog: {
    all: () => ["pip", "catalog"] as const,
    products: (scope: {
      sourceCode?: string | null;
      q?: string;
      status?: string | null;
      stockStatus?: string | null;
      page: number;
      pageSize: number;
    }) => ["pip", "catalog", "products", scope] as const,
  },

  channels: {
    all: () => ["pip", "channels"] as const,
    gsc: (
      slice: string,
      scope: {
        propertyCode?: string | null;
        dateFrom: string;
        dateTo: string;
        extra?: Record<string, unknown>;
      },
    ) => ["pip", "channels", "gsc", slice, scope] as const,
    ga4: (
      slice: string,
      scope: {
        propertyCode?: string | null;
        dateFrom: string;
        dateTo: string;
        extra?: Record<string, unknown>;
      },
    ) => ["pip", "channels", "ga4", slice, scope] as const,
    ads: (
      slice: string,
      scope: {
        accountCode?: string | null;
        dateFrom: string;
        dateTo: string;
        extra?: Record<string, unknown>;
      },
    ) => ["pip", "channels", "ads", slice, scope] as const,
  },

  stewardship: {
    all: () => ["pip", "stewardship"] as const,
    sources: () => ["pip", "stewardship", "sources"] as const,
    runs: (limit?: number) =>
      ["pip", "stewardship", "runs", limit ?? 50] as const,
    reconciliationSummary: () =>
      ["pip", "stewardship", "reconciliation-summary"] as const,
    candidatesPage: (scope: Record<string, unknown>) =>
      ["pip", "stewardship", "candidates-page", scope] as const,
    decisionsPage: (scope: Record<string, unknown>) =>
      ["pip", "stewardship", "decisions-page", scope] as const,
    intraStoreIssues: (scope: Record<string, unknown>) =>
      ["pip", "stewardship", "intra-store-issues", scope] as const,
    attributionQuality: (scope: Record<string, unknown>) =>
      ["pip", "stewardship", "attribution-quality", scope] as const,
  },

  sync: {
    all: () => ["pip", "sync"] as const,
    status: (sourceCode?: string | null) =>
      ["pip", "sync", "status", sourceCode ?? "__all__"] as const,
    jobs: (scope: {
      sourceCode?: string | null;
      datasetKind?: string | null;
      status?: string | null;
      page: number;
      pageSize: number;
    }) => ["pip", "sync", "jobs", scope] as const,
  },
} as const;
