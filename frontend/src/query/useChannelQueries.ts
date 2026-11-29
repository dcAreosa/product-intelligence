import { keepPreviousData, useQuery } from "@tanstack/react-query";
import {
  type AdsMatchStatus,
  type AdsProductSortField,
  type AdsSortDirection,
  fetchAdsCampaigns,
  fetchAdsImports,
  fetchAdsProducts,
  fetchAdsSummary,
} from "../api/ads";
import {
  type AttributionStatus,
  type ProductSortField as Ga4ProductSortField,
  type SortDirection as Ga4SortDirection,
  fetchAnalyticsDaily,
  fetchAnalyticsImports,
  fetchAnalyticsItems,
  fetchAnalyticsProducts,
  fetchAnalyticsSummary,
} from "../api/analytics";
import {
  type GscPageSortField,
  type GscProductSortField,
  type SortDirection as GscSortDirection,
  type GscUrlClassification,
  fetchGscImports,
  fetchGscPages,
  fetchGscProducts,
  fetchGscSummary,
} from "../api/gsc";
import { pipQueryKeys } from "./queryKeys";
import { QUERY_POLICIES, resolveAnalyticalWindowPolicy } from "./queryPolicies";

// =============================================================================
// Google Search Console (GSC) Channel Queries
// =============================================================================

export function useGscSummaryQuery(params: {
  propertyCode: string | null;
  dateFrom: string;
  dateTo: string;
  enabled?: boolean;
}) {
  const policy = resolveAnalyticalWindowPolicy(params.dateTo);
  return useQuery({
    queryKey: pipQueryKeys.channels.gsc("summary", {
      propertyCode: params.propertyCode,
      dateFrom: params.dateFrom,
      dateTo: params.dateTo,
    }),
    queryFn: ({ signal }) => {
      if (!params.propertyCode) {
        throw new Error("GSC property code is required.");
      }
      return fetchGscSummary(
        {
          propertyCode: params.propertyCode,
          dateFrom: params.dateFrom,
          dateTo: params.dateTo,
        },
        signal,
      );
    },
    enabled: Boolean(params.propertyCode) && (params.enabled ?? true),
    staleTime: policy.staleTime,
    gcTime: policy.gcTime,
  });
}

export function useGscProductsQuery(params: {
  propertyCode: string | null;
  dateFrom: string;
  dateTo: string;
  page: number;
  pageSize: number;
  sortBy: GscProductSortField;
  sortDir: GscSortDirection;
  q?: string;
  enabled?: boolean;
}) {
  const policy = resolveAnalyticalWindowPolicy(params.dateTo);
  return useQuery({
    queryKey: pipQueryKeys.channels.gsc("products", {
      propertyCode: params.propertyCode,
      dateFrom: params.dateFrom,
      dateTo: params.dateTo,
      extra: {
        page: params.page,
        pageSize: params.pageSize,
        sortBy: params.sortBy,
        sortDir: params.sortDir,
        q: params.q ?? "",
      },
    }),
    queryFn: ({ signal }) => {
      if (!params.propertyCode) {
        throw new Error("GSC property code is required.");
      }
      return fetchGscProducts(
        {
          propertyCode: params.propertyCode,
          dateFrom: params.dateFrom,
          dateTo: params.dateTo,
          page: params.page,
          pageSize: params.pageSize,
          sortBy: params.sortBy,
          sortDir: params.sortDir,
          q: params.q,
        },
        signal,
      );
    },
    enabled: Boolean(params.propertyCode) && (params.enabled ?? true),
    placeholderData: keepPreviousData,
    staleTime: policy.staleTime,
    gcTime: policy.gcTime,
  });
}

export function useGscPagesQuery(params: {
  propertyCode: string | null;
  dateFrom: string;
  dateTo: string;
  classification?: GscUrlClassification | "";
  page: number;
  pageSize: number;
  sortBy: GscPageSortField;
  sortDir: GscSortDirection;
  q?: string;
  enabled?: boolean;
}) {
  const policy = resolveAnalyticalWindowPolicy(params.dateTo);
  return useQuery({
    queryKey: pipQueryKeys.channels.gsc("pages", {
      propertyCode: params.propertyCode,
      dateFrom: params.dateFrom,
      dateTo: params.dateTo,
      extra: {
        classification: params.classification ?? "",
        page: params.page,
        pageSize: params.pageSize,
        sortBy: params.sortBy,
        sortDir: params.sortDir,
        q: params.q ?? "",
      },
    }),
    queryFn: ({ signal }) => {
      if (!params.propertyCode) {
        throw new Error("GSC property code is required.");
      }
      return fetchGscPages(
        {
          propertyCode: params.propertyCode,
          dateFrom: params.dateFrom,
          dateTo: params.dateTo,
          classification: params.classification,
          page: params.page,
          pageSize: params.pageSize,
          sortBy: params.sortBy,
          sortDir: params.sortDir,
          q: params.q,
        },
        signal,
      );
    },
    enabled: Boolean(params.propertyCode) && (params.enabled ?? true),
    placeholderData: keepPreviousData,
    staleTime: policy.staleTime,
    gcTime: policy.gcTime,
  });
}

export function useGscImportsQuery(
  propertyCode: string | null,
  enabled = true,
) {
  return useQuery({
    queryKey: pipQueryKeys.channels.gsc("imports", {
      propertyCode,
      dateFrom: "",
      dateTo: "",
    }),
    queryFn: ({ signal }) => fetchGscImports(propertyCode ?? undefined, signal),
    enabled: Boolean(propertyCode) && enabled,
    staleTime: QUERY_POLICIES.contextMetadata.staleTime,
    gcTime: QUERY_POLICIES.contextMetadata.gcTime,
  });
}

// =============================================================================
// Google Analytics 4 (GA4) Channel Queries
// =============================================================================

export function useGa4SummaryQuery(params: {
  propertyCode: string | null;
  dateFrom: string;
  dateTo: string;
  enabled?: boolean;
}) {
  const policy = resolveAnalyticalWindowPolicy(params.dateTo);
  return useQuery({
    queryKey: pipQueryKeys.channels.ga4("summary", {
      propertyCode: params.propertyCode,
      dateFrom: params.dateFrom,
      dateTo: params.dateTo,
    }),
    queryFn: ({ signal }) => {
      if (!params.propertyCode) {
        throw new Error("GA4 property code is required.");
      }
      return fetchAnalyticsSummary(
        {
          propertyCode: params.propertyCode,
          dateFrom: params.dateFrom,
          dateTo: params.dateTo,
        },
        signal,
      );
    },
    enabled: Boolean(params.propertyCode) && (params.enabled ?? true),
    staleTime: policy.staleTime,
    gcTime: policy.gcTime,
  });
}

export function useGa4ProductsQuery(params: {
  propertyCode: string | null;
  dateFrom: string;
  dateTo: string;
  q?: string;
  sortBy: Ga4ProductSortField;
  sortDir: Ga4SortDirection;
  page: number;
  pageSize: number;
  enabled?: boolean;
}) {
  const policy = resolveAnalyticalWindowPolicy(params.dateTo);
  return useQuery({
    queryKey: pipQueryKeys.channels.ga4("products", {
      propertyCode: params.propertyCode,
      dateFrom: params.dateFrom,
      dateTo: params.dateTo,
      extra: {
        q: params.q ?? "",
        sortBy: params.sortBy,
        sortDir: params.sortDir,
        page: params.page,
        pageSize: params.pageSize,
      },
    }),
    queryFn: ({ signal }) => {
      if (!params.propertyCode) {
        throw new Error("GA4 property code is required.");
      }
      return fetchAnalyticsProducts(
        {
          propertyCode: params.propertyCode,
          dateFrom: params.dateFrom,
          dateTo: params.dateTo,
          q: params.q,
          sortBy: params.sortBy,
          sortDir: params.sortDir,
          page: params.page,
          pageSize: params.pageSize,
        },
        signal,
      );
    },
    enabled: Boolean(params.propertyCode) && (params.enabled ?? true),
    placeholderData: keepPreviousData,
    staleTime: policy.staleTime,
    gcTime: policy.gcTime,
  });
}

export function useGa4ItemsQuery(params: {
  propertyCode: string | null;
  dateFrom: string;
  dateTo: string;
  status?: AttributionStatus | "";
  itemId?: string;
  page: number;
  pageSize: number;
  enabled?: boolean;
}) {
  const policy = resolveAnalyticalWindowPolicy(params.dateTo);
  return useQuery({
    queryKey: pipQueryKeys.channels.ga4("items", {
      propertyCode: params.propertyCode,
      dateFrom: params.dateFrom,
      dateTo: params.dateTo,
      extra: {
        status: params.status ?? "",
        itemId: params.itemId ?? "",
        page: params.page,
        pageSize: params.pageSize,
      },
    }),
    queryFn: ({ signal }) => {
      if (!params.propertyCode) {
        throw new Error("GA4 property code is required.");
      }
      return fetchAnalyticsItems(
        {
          propertyCode: params.propertyCode,
          dateFrom: params.dateFrom,
          dateTo: params.dateTo,
          status: params.status,
          itemId: params.itemId,
          page: params.page,
          pageSize: params.pageSize,
        },
        signal,
      );
    },
    enabled: Boolean(params.propertyCode) && (params.enabled ?? true),
    placeholderData: keepPreviousData,
    staleTime: policy.staleTime,
    gcTime: policy.gcTime,
  });
}

export function useGa4DailyQuery(params: {
  propertyCode: string | null;
  dateFrom: string;
  dateTo: string;
  enabled?: boolean;
}) {
  const policy = resolveAnalyticalWindowPolicy(params.dateTo);
  return useQuery({
    queryKey: pipQueryKeys.channels.ga4("daily", {
      propertyCode: params.propertyCode,
      dateFrom: params.dateFrom,
      dateTo: params.dateTo,
    }),
    queryFn: ({ signal }) => {
      if (!params.propertyCode) {
        throw new Error("GA4 property code is required.");
      }
      return fetchAnalyticsDaily(
        {
          propertyCode: params.propertyCode,
          dateFrom: params.dateFrom,
          dateTo: params.dateTo,
        },
        signal,
      );
    },
    enabled: Boolean(params.propertyCode) && (params.enabled ?? true),
    staleTime: policy.staleTime,
    gcTime: policy.gcTime,
  });
}

export function useGa4ImportsQuery(
  propertyCode: string | null,
  enabled = true,
) {
  return useQuery({
    queryKey: pipQueryKeys.channels.ga4("imports", {
      propertyCode,
      dateFrom: "",
      dateTo: "",
    }),
    queryFn: ({ signal }) =>
      fetchAnalyticsImports(
        { propertyCode: propertyCode ?? undefined, page: 1, pageSize: 10 },
        signal,
      ),
    enabled: Boolean(propertyCode) && enabled,
    staleTime: QUERY_POLICIES.contextMetadata.staleTime,
    gcTime: QUERY_POLICIES.contextMetadata.gcTime,
  });
}

// =============================================================================
// Google Ads Channel Queries
// =============================================================================

export function useAdsSummaryQuery(params: {
  accountCode: string | null;
  dateFrom: string;
  dateTo: string;
  enabled?: boolean;
}) {
  const policy = resolveAnalyticalWindowPolicy(params.dateTo);
  return useQuery({
    queryKey: pipQueryKeys.channels.ads("summary", {
      accountCode: params.accountCode,
      dateFrom: params.dateFrom,
      dateTo: params.dateTo,
    }),
    queryFn: ({ signal }) => {
      if (!params.accountCode) {
        throw new Error("Google Ads account code is required.");
      }
      return fetchAdsSummary(
        {
          accountCode: params.accountCode,
          dateFrom: params.dateFrom,
          dateTo: params.dateTo,
        },
        signal,
      );
    },
    enabled: Boolean(params.accountCode) && (params.enabled ?? true),
    staleTime: policy.staleTime,
    gcTime: policy.gcTime,
  });
}

export function useAdsCampaignsQuery(params: {
  accountCode: string | null;
  dateFrom: string;
  dateTo: string;
  enabled?: boolean;
}) {
  const policy = resolveAnalyticalWindowPolicy(params.dateTo);
  return useQuery({
    queryKey: pipQueryKeys.channels.ads("campaigns", {
      accountCode: params.accountCode,
      dateFrom: params.dateFrom,
      dateTo: params.dateTo,
    }),
    queryFn: ({ signal }) => {
      if (!params.accountCode) {
        throw new Error("Google Ads account code is required.");
      }
      return fetchAdsCampaigns(
        {
          accountCode: params.accountCode,
          dateFrom: params.dateFrom,
          dateTo: params.dateTo,
        },
        signal,
      );
    },
    enabled: Boolean(params.accountCode) && (params.enabled ?? true),
    staleTime: policy.staleTime,
    gcTime: policy.gcTime,
  });
}

export function useAdsProductsQuery(params: {
  accountCode: string | null;
  dateFrom: string;
  dateTo: string;
  matchStatus?: AdsMatchStatus | "";
  productLanguage?: string;
  productFeedLabel?: string;
  q?: string;
  sortBy: AdsProductSortField;
  sortDir: AdsSortDirection;
  page: number;
  pageSize: number;
  enabled?: boolean;
}) {
  const policy = resolveAnalyticalWindowPolicy(params.dateTo);
  return useQuery({
    queryKey: pipQueryKeys.channels.ads("products", {
      accountCode: params.accountCode,
      dateFrom: params.dateFrom,
      dateTo: params.dateTo,
      extra: {
        matchStatus: params.matchStatus ?? "",
        productLanguage: params.productLanguage ?? "",
        productFeedLabel: params.productFeedLabel ?? "",
        q: params.q ?? "",
        sortBy: params.sortBy,
        sortDir: params.sortDir,
        page: params.page,
        pageSize: params.pageSize,
      },
    }),
    queryFn: ({ signal }) => {
      if (!params.accountCode) {
        throw new Error("Google Ads account code is required.");
      }
      return fetchAdsProducts(
        {
          accountCode: params.accountCode,
          dateFrom: params.dateFrom,
          dateTo: params.dateTo,
          matchStatus: params.matchStatus,
          productLanguage: params.productLanguage,
          productFeedLabel: params.productFeedLabel,
          q: params.q,
          sortBy: params.sortBy,
          sortDir: params.sortDir,
          page: params.page,
          pageSize: params.pageSize,
        },
        signal,
      );
    },
    enabled: Boolean(params.accountCode) && (params.enabled ?? true),
    placeholderData: keepPreviousData,
    staleTime: policy.staleTime,
    gcTime: policy.gcTime,
  });
}

export function useAdsImportsQuery(accountCode: string | null, enabled = true) {
  return useQuery({
    queryKey: pipQueryKeys.channels.ads("imports", {
      accountCode,
      dateFrom: "",
      dateTo: "",
    }),
    queryFn: ({ signal }) => fetchAdsImports(accountCode ?? undefined, signal),
    enabled: Boolean(accountCode) && enabled,
    staleTime: QUERY_POLICIES.contextMetadata.staleTime,
    gcTime: QUERY_POLICIES.contextMetadata.gcTime,
  });
}
