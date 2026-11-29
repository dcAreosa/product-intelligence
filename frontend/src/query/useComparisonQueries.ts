import { useQuery } from "@tanstack/react-query";
import {
  type CohortFilterCriteria,
  type CohortKind,
  type ComparisonProductTarget,
  postCohortComparison,
  postPeriodComparison,
  postProductComparison,
} from "../api/intelligence";
import {
  MAX_COMPARISON_WINDOW_DAYS,
  validateDateWindow,
} from "../routing/urlState";
import { pipQueryKeys } from "./queryKeys";
import { resolveAnalyticalWindowPolicy } from "./queryPolicies";

export interface UseProductComparisonParams {
  sourceCode: string | null;
  targets: ComparisonProductTarget[];
  dateFrom: string;
  dateTo: string;
  gscPropertyCode?: string | null;
  ga4PropertyCode?: string | null;
  adsAccountCode?: string | null;
  includePreviousPeriod?: boolean;
  enabled?: boolean;
}

/**
 * Read-only product-to-product comparison (POST /api/v1/intelligence/comparisons/products).
 * Strictly gated to 2-5 same-store targets and <= 180-day analytical comparison windows.
 */
export function useProductComparisonQuery(params: UseProductComparisonParams) {
  const windowPolicy = resolveAnalyticalWindowPolicy(params.dateTo);
  const sourceCode = params.sourceCode ?? "";
  const windowCheck = validateDateWindow(
    params.dateFrom,
    params.dateTo,
    MAX_COMPARISON_WINDOW_DAYS,
  );
  const validTargets = params.targets.filter(
    (t) =>
      Number.isInteger(t.canonical_product_id) && t.canonical_product_id > 0,
  );
  const enabled =
    Boolean(sourceCode) &&
    validTargets.length >= 2 &&
    validTargets.length <= 5 &&
    windowCheck.valid &&
    (params.enabled ?? true);

  return useQuery({
    queryKey: pipQueryKeys.intelligence.compareProducts({
      sourceCode,
      targets: validTargets,
      dateFrom: params.dateFrom,
      dateTo: params.dateTo,
      gscPropertyCode: params.gscPropertyCode ?? null,
      ga4PropertyCode: params.ga4PropertyCode ?? null,
      adsAccountCode: params.adsAccountCode ?? null,
      includePreviousPeriod: params.includePreviousPeriod ?? false,
    }),
    queryFn: ({ signal }) =>
      postProductComparison(
        {
          source_code: sourceCode,
          targets: validTargets,
          date_from: params.dateFrom,
          date_to: params.dateTo,
          gsc_property_code: params.gscPropertyCode ?? undefined,
          ga4_property_code: params.ga4PropertyCode ?? undefined,
          ads_account_code: params.adsAccountCode ?? undefined,
          include_previous_period: params.includePreviousPeriod ?? false,
        },
        signal,
      ),
    enabled,
    staleTime: windowPolicy.staleTime,
    gcTime: windowPolicy.gcTime,
  });
}

export interface UsePeriodComparisonParams {
  sourceCode: string | null;
  targets: ComparisonProductTarget[];
  dateFrom: string;
  dateTo: string;
  gscPropertyCode?: string | null;
  ga4PropertyCode?: string | null;
  adsAccountCode?: string | null;
  enabled?: boolean;
}

/**
 * Read-only reporting-period comparison (POST /api/v1/intelligence/comparisons/periods).
 * Strictly enforces equal-duration <= 180-day window bounds.
 */
export function usePeriodComparisonQuery(params: UsePeriodComparisonParams) {
  const windowPolicy = resolveAnalyticalWindowPolicy(params.dateTo);
  const sourceCode = params.sourceCode ?? "";
  const windowCheck = validateDateWindow(
    params.dateFrom,
    params.dateTo,
    MAX_COMPARISON_WINDOW_DAYS,
  );
  const validTargets = params.targets.filter(
    (t) =>
      Number.isInteger(t.canonical_product_id) && t.canonical_product_id > 0,
  );
  const enabled =
    Boolean(sourceCode) &&
    validTargets.length >= 1 &&
    validTargets.length <= 5 &&
    windowCheck.valid &&
    (params.enabled ?? true);

  return useQuery({
    queryKey: pipQueryKeys.intelligence.comparePeriods({
      sourceCode,
      targets: validTargets,
      dateFrom: params.dateFrom,
      dateTo: params.dateTo,
      gscPropertyCode: params.gscPropertyCode ?? null,
      ga4PropertyCode: params.ga4PropertyCode ?? null,
      adsAccountCode: params.adsAccountCode ?? null,
    }),
    queryFn: ({ signal }) =>
      postPeriodComparison(
        {
          source_code: sourceCode,
          targets: validTargets,
          date_from: params.dateFrom,
          date_to: params.dateTo,
          gsc_property_code: params.gscPropertyCode ?? undefined,
          ga4_property_code: params.ga4PropertyCode ?? undefined,
          ads_account_code: params.adsAccountCode ?? undefined,
        },
        signal,
      ),
    enabled,
    staleTime: windowPolicy.staleTime,
    gcTime: windowPolicy.gcTime,
  });
}

export interface UseCohortComparisonParams {
  sourceCode: string | null;
  target: ComparisonProductTarget | null;
  cohortType: CohortKind;
  cohortTargets?: ComparisonProductTarget[];
  filters?: CohortFilterCriteria;
  excludeTarget: boolean;
  dateFrom: string;
  dateTo: string;
  gscPropertyCode?: string | null;
  ga4PropertyCode?: string | null;
  adsAccountCode?: string | null;
  enabled?: boolean;
}

/**
 * Read-only cohort benchmark query (POST /api/v1/intelligence/comparisons/cohort).
 * Always resolves the actual user-selected target product; never substitutes a demo target.
 */
export function useCohortComparisonQuery(params: UseCohortComparisonParams) {
  const windowPolicy = resolveAnalyticalWindowPolicy(params.dateTo);
  const sourceCode = params.sourceCode ?? "";
  const targetId = params.target?.canonical_product_id ?? 0;
  const windowCheck = validateDateWindow(
    params.dateFrom,
    params.dateTo,
    MAX_COMPARISON_WINDOW_DAYS,
  );

  const validExplicitPeers =
    params.cohortTargets?.filter(
      (t) =>
        Number.isInteger(t.canonical_product_id) && t.canonical_product_id > 0,
    ) ?? [];

  const explicitReady =
    params.cohortType !== "explicit_products" || validExplicitPeers.length >= 1;

  const enabled =
    Boolean(sourceCode) &&
    targetId > 0 &&
    windowCheck.valid &&
    explicitReady &&
    (params.enabled ?? true);

  return useQuery({
    queryKey: pipQueryKeys.intelligence.compareCohort({
      sourceCode,
      target: params.target ?? { canonical_product_id: 0 },
      cohortType: params.cohortType,
      externalCategoryId: params.filters?.external_category_id ?? null,
      categoryName: params.filters?.category_name ?? null,
      status: params.filters?.status ?? null,
      stockStatus: params.filters?.stock_status ?? null,
      cohortTargetIds: validExplicitPeers.map((t) => t.canonical_product_id),
      excludeTarget: params.excludeTarget,
      dateFrom: params.dateFrom,
      dateTo: params.dateTo,
      gscPropertyCode: params.gscPropertyCode ?? null,
      ga4PropertyCode: params.ga4PropertyCode ?? null,
      adsAccountCode: params.adsAccountCode ?? null,
    }),
    queryFn: ({ signal }) => {
      if (!params.target) {
        throw new Error("Cohort target product is required.");
      }
      return postCohortComparison(
        {
          source_code: sourceCode,
          target: params.target,
          cohort_type: params.cohortType,
          cohort_targets:
            params.cohortType === "explicit_products"
              ? validExplicitPeers
              : undefined,
          filters: params.filters,
          exclude_target: params.excludeTarget,
          date_from: params.dateFrom,
          date_to: params.dateTo,
          gsc_property_code: params.gscPropertyCode ?? undefined,
          ga4_property_code: params.ga4PropertyCode ?? undefined,
          ads_account_code: params.adsAccountCode ?? undefined,
        },
        signal,
      );
    },
    enabled,
    staleTime: windowPolicy.staleTime,
    gcTime: windowPolicy.gcTime,
  });
}
