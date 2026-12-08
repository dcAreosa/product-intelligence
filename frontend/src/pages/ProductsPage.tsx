import {
  ActionIcon,
  Alert,
  Button,
  Group,
  NativeSelect,
  Paper,
  SegmentedControl,
  Select,
  Stack,
  Text,
  TextInput,
  Title,
  UnstyledButton,
  useComputedColorScheme,
} from "@mantine/core";
import { useMediaQuery } from "@mantine/hooks";
import {
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  Filter,
  RotateCcw,
  Search,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Link,
  useLocation,
  useNavigationType,
  useOutletContext,
} from "react-router";
import {
  type AssortmentScope,
  type IntelligenceSortField,
  type UnifiedProductListItem,
  categoryOptionKey,
  findDuplicateCategoryNames,
  formatCategoryOptionLabel,
  normalizeCategoryOptions,
  resolveCategoryFilterPayload,
} from "../api/intelligence";
import { formatPropertyOptionLabel } from "../api/intelligenceFormat";
import { AnalyticalState } from "../components/analytical/AnalyticalState";
import type { ChannelAvailabilityEntry } from "../components/analytical/ProvenanceDrawer";
import { SemanticPill } from "../components/analytical/SemanticPill";
import type { PipShellOutletContext } from "../components/layout/PipAppShell";
import { AllStoresCatalogTable } from "../components/products/AllStoresCatalogTable";
import {
  ComparisonSelectionTray,
  type SelectedProductSummary,
} from "../components/products/ComparisonSelectionTray";
import { ExplorerMetricFilterBar } from "../components/products/ExplorerMetricFilterBar";
import { ExplorerWorkflowPresetBar } from "../components/products/ExplorerWorkflowPresetBar";
import { ProductPaginationBar } from "../components/products/ProductPaginationBar";
import {
  type ColumnPreset,
  SelectedStoreProductsTable,
} from "../components/products/SelectedStoreProductsTable";
import { decodeHtmlEntities } from "../domain/analyticalFormat";
import { resolveBoundProperty } from "../domain/capabilities";
import {
  type ExplorerWorkflowPreset,
  formatSortDirectionLabel,
  formatSortFieldLabel,
  getGroupedSortOptions,
} from "../domain/explorerWorkflows";
import { translateApiError } from "../query/errorTranslation";
import {
  useAllStoresCatalogQuery,
  useUnifiedProductsQuery,
} from "../query/useProductQueries";
import { MAX_COMPARE_PRODUCTS, type ProductsScope } from "../routing/urlState";
import { getSemanticToneColors } from "../theme/pipTheme";

const STATUS_OPTIONS = [
  { value: "publish", label: "Published" },
  { value: "draft", label: "Draft" },
  { value: "private", label: "Private" },
  { value: "archived", label: "Archived" },
];

const STOCK_OPTIONS = [
  { value: "instock", label: "In stock" },
  { value: "outofstock", label: "Out of stock" },
  { value: "onbackorder", label: "On backorder" },
];

const SEARCH_DEBOUNCE_MS = 300;

interface PageRecoveryNotice {
  key: string;
  message: string;
}

export function ProductsPage() {
  const {
    capabilities,
    activeContext,
    urlState,
    openProvenance,
    setPageProvenance,
  } = useOutletContext<PipShellOutletContext>();
  const location = useLocation();
  const navigationType = useNavigationType();
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";
  const warnColors = getSemanticToneColors("warn", dark);
  const infoColors = getSemanticToneColors("accent", dark);

  const { state, updateUrlState, buildHref, returnOrigin } = urlState;
  const isAllStores = state.scope === "all_stores";
  const selectedStoreCode =
    capabilities.status === "ready"
      ? (capabilities.selectedSource?.code ?? null)
      : null;

  // F01: Authoritative URL search model with explicit user-edit debounce timer.
  // External URL changes (Back/Forward, store/scope/filter changes) cancel any pending
  // debounce so stale input drafts can never overwrite newer browser history state.
  const [searchDraft, setSearchDraft] = useState(state.q);
  const debounceTimerRef = useRef<number | null>(null);
  const latestUpdateRef = useRef(updateUrlState);
  const latestCommittedQRef = useRef(state.q);

  latestUpdateRef.current = updateUrlState;
  latestCommittedQRef.current = state.q;

  const cancelPendingSearch = useCallback(() => {
    if (debounceTimerRef.current !== null) {
      window.clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
  }, []);

  // Cancel any pending debounce on unmount
  useEffect(() => cancelPendingSearch, [cancelPendingSearch]);

  // Synchronize draft input and invalidate pending timers on external navigation
  // (actual Back/Forward POP transition or changes to query/store/scope/filters),
  // while leaving active search input untouched during compare-selection toggles.
  const prevSearchSyncRef = useRef({
    locationKey: location.key,
    q: state.q,
    store: state.store,
    scope: state.scope,
    category: state.category,
    stock: state.stock,
    status: state.status,
    ga4Property: state.ga4Property,
  });
  useEffect(() => {
    const prev = prevSearchSyncRef.current;
    const isHistoryPop =
      navigationType === "POP" && location.key !== prev.locationKey;
    const filterOrQueryChanged =
      state.q !== prev.q ||
      state.store !== prev.store ||
      state.scope !== prev.scope ||
      state.category !== prev.category ||
      state.stock !== prev.stock ||
      state.status !== prev.status ||
      state.ga4Property !== prev.ga4Property;
    prevSearchSyncRef.current = {
      locationKey: location.key,
      q: state.q,
      store: state.store,
      scope: state.scope,
      category: state.category,
      stock: state.stock,
      status: state.status,
      ga4Property: state.ga4Property,
    };
    if (isHistoryPop || filterOrQueryChanged) {
      cancelPendingSearch();
      setSearchDraft(state.q);
    }
  }, [
    location.key,
    navigationType,
    state.q,
    state.store,
    state.scope,
    state.category,
    state.stock,
    state.status,
    state.ga4Property,
    cancelPendingSearch,
  ]);

  const commitSearchNow = useCallback(
    (rawValue: string, options?: { replace?: boolean }) => {
      cancelPendingSearch();
      const trimmed = rawValue.trim();
      setSearchDraft(trimmed);
      if (trimmed !== latestCommittedQRef.current) {
        latestUpdateRef.current(
          { q: trimmed, page: 1 },
          { replace: options?.replace ?? true },
        );
      }
    },
    [cancelPendingSearch],
  );

  const handleSearchInputChange = useCallback(
    (nextRaw: string) => {
      setSearchDraft(nextRaw);
      cancelPendingSearch();
      const trimmed = nextRaw.trim();
      debounceTimerRef.current = window.setTimeout(() => {
        debounceTimerRef.current = null;
        if (trimmed !== latestCommittedQRef.current) {
          latestUpdateRef.current({ q: trimmed, page: 1 }, { replace: true });
        }
      }, SEARCH_DEBOUNCE_MS);
    },
    [cancelPendingSearch],
  );

  const [columnPreset, setColumnPreset] = useState<ColumnPreset>("all");
  const [pageRecoveryNotice, setPageRecoveryNotice] =
    useState<PageRecoveryNotice | null>(null);
  const lastRecoveredPageKeyRef = useRef<string>("");
  const [selectedMetaById, setSelectedMetaById] = useState<
    Record<number, SelectedProductSummary>
  >({});

  // Clear ephemeral chip labels when switching store or entering All Stores Catalog
  useEffect(() => {
    setSelectedMetaById({});
  }, [selectedStoreCode, isAllStores]);

  // Reset column preset to "all" if switching to a store without that channel
  useEffect(() => {
    if (
      (columnPreset === "gsc" && !capabilities.channels.hasGsc) ||
      (columnPreset === "ga4" && !capabilities.channels.hasGa4) ||
      (columnPreset === "ads" && !capabilities.channels.hasAds)
    ) {
      setColumnPreset("all");
    }
  }, [
    columnPreset,
    capabilities.channels.hasGsc,
    capabilities.channels.hasGa4,
    capabilities.channels.hasAds,
  ]);

  // ID-disambiguated category options from store-scoped context
  const categoryOptions = useMemo(() => {
    if (isAllStores || !activeContext) return [];
    return normalizeCategoryOptions(
      activeContext.category_options,
      activeContext.categories,
    );
  }, [isAllStores, activeContext]);

  const categorySelectData = useMemo(() => {
    const duplicateNames = findDuplicateCategoryNames(categoryOptions);
    return categoryOptions
      .map((opt) => ({
        value: categoryOptionKey(opt),
        label: formatCategoryOptionLabel(opt, duplicateNames),
      }))
      .sort((a, b) => a.label.localeCompare(b.label, "es"));
  }, [categoryOptions]);

  const activeSourceOption = useMemo(
    () =>
      !isAllStores && activeContext
        ? (activeContext.sources.find((s) => s.code === state.store) ?? null)
        : null,
    [isAllStores, activeContext, state.store],
  );

  const sortSelectData = useMemo(
    () => getGroupedSortOptions(capabilities),
    [capabilities],
  );

  const isMobileViewport = useMediaQuery("(max-width: 47.99em)", false, {
    getInitialValueInEffect: true,
  });
  const [mobileFiltersOpen, setMobileFiltersOpen] = useState(false);
  const [filterAdjustmentNote, setFilterAdjustmentNote] = useState<
    string | null
  >(null);

  const resolvedCategory = useMemo(
    () => resolveCategoryFilterPayload(state.category ?? ""),
    [state.category],
  );

  // Active GA4 property binding (allows inspecting legacy/currency-mismatched properties safely)
  const boundGa4 = useMemo(
    () => resolveBoundProperty(capabilities.channels.ga4, state.ga4Property),
    [capabilities.channels.ga4, state.ga4Property],
  );
  const boundAds = useMemo(
    () => resolveBoundProperty(capabilities.channels.ads, state.adsAccount),
    [capabilities.channels.ads, state.adsAccount],
  );

  // Avoid displaying/requesting telemetry sort fields (gsc_*/ga4_*/ads_*) on catalog-only stores
  const effectiveSortBy: IntelligenceSortField = useMemo(() => {
    if (!capabilities.channels.hasGsc && state.sortBy.startsWith("gsc_")) {
      return "title";
    }
    if (!capabilities.channels.hasGa4 && state.sortBy.startsWith("ga4_")) {
      return "title";
    }
    if (!capabilities.channels.hasAds && state.sortBy.startsWith("ads_")) {
      return "title";
    }
    return state.sortBy;
  }, [
    capabilities.channels.hasGsc,
    capabilities.channels.hasGa4,
    capabilities.channels.hasAds,
    state.sortBy,
  ]);

  const effectiveSortDir =
    effectiveSortBy !== state.sortBy ? "asc" : state.sortDir;

  // Selected Store query
  const unifiedQuery = useUnifiedProductsQuery({
    sourceCode: selectedStoreCode,
    dateFrom: state.dateFrom,
    dateTo: state.dateTo,
    ga4PropertyCode: boundGa4.active?.property_code ?? null,
    adsAccountCode: boundAds.active?.property_code ?? null,
    q: state.q,
    externalCategoryId: resolvedCategory.external_category_id,
    category: resolvedCategory.category_name,
    status: state.status,
    stockStatus: state.stock,
    assortmentScope: state.assortment,
    metricFilters: state.metricFilters,
    sortBy: effectiveSortBy,
    sortDir: effectiveSortDir,
    page: state.page,
    pageSize: state.pageSize,
    enabled:
      capabilities.status === "ready" &&
      !isAllStores &&
      Boolean(selectedStoreCode),
  });

  // All Stores Catalog query
  const allStoresQuery = useAllStoresCatalogQuery({
    q: state.q,
    status: state.status,
    stockStatus: state.stock,
    page: state.page,
    pageSize: state.pageSize,
    enabled: capabilities.status === "ready" && isAllStores,
  });

  // Cache seen row metadata so selection tray keeps readable SKU/title labels across search/pagination
  useEffect(() => {
    if (isAllStores || !unifiedQuery.data?.items.length) return;
    setSelectedMetaById((prev) => {
      let changed = false;
      const next = { ...prev };
      for (const item of unifiedQuery.data.items) {
        const title = decodeHtmlEntities(item.canonical_title);
        const existing = next[item.canonical_product_id];
        if (
          !existing ||
          existing.title !== title ||
          existing.sku !== item.sku ||
          existing.primaryThumbnailUrl !== (item.primary_thumbnail_url ?? null)
        ) {
          next[item.canonical_product_id] = {
            canonicalId: item.canonical_product_id,
            title,
            sku: item.sku,
            primaryThumbnailUrl: item.primary_thumbnail_url ?? null,
          };
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [isAllStores, unifiedQuery.data]);

  const handleToggleCompareId = useCallback(
    (item: UnifiedProductListItem) => {
      const id = item.canonical_product_id;
      setSelectedMetaById((prev) => ({
        ...prev,
        [id]: {
          canonicalId: id,
          title: decodeHtmlEntities(item.canonical_title),
          sku: item.sku,
          primaryThumbnailUrl: item.primary_thumbnail_url ?? null,
        },
      }));
      updateUrlState(
        (current) => {
          const exists = current.compareIds.includes(id);
          if (exists) {
            return {
              compareIds: current.compareIds.filter((x) => x !== id),
            };
          }
          if (current.compareIds.length >= MAX_COMPARE_PRODUCTS) {
            return {};
          }
          return { compareIds: [...current.compareIds, id] };
        },
        { replace: true },
      );
    },
    [updateUrlState],
  );

  const handleRemoveCompareId = useCallback(
    (canonicalId: number) => {
      updateUrlState(
        (current) => ({
          compareIds: current.compareIds.filter((x) => x !== canonicalId),
        }),
        { replace: true },
      );
    },
    [updateUrlState],
  );

  const handleClearCompareIds = useCallback(() => {
    updateUrlState({ compareIds: [] }, { replace: true });
  }, [updateUrlState]);

  const compareSelectedHref = useMemo(
    () =>
      buildHref("/compare", {
        compareMode: "products",
        compareIds: state.compareIds,
      }),
    [buildHref, state.compareIds],
  );

  // F02: Recover out-of-range page numbers when total > 0 without showing a fake empty state
  const activePageMeta = isAllStores ? allStoresQuery.data : unifiedQuery.data;
  const activeIsFetching = isAllStores
    ? allStoresQuery.isFetching
    : unifiedQuery.isFetching;
  const isOutOfRangePage = Boolean(
    !activeIsFetching &&
    activePageMeta &&
    activePageMeta.total > 0 &&
    activePageMeta.items.length === 0 &&
    state.page > Math.max(1, activePageMeta.total_pages),
  );

  useEffect(() => {
    if (!isOutOfRangePage || !activePageMeta) {
      return;
    }
    const maxPages = Math.max(1, activePageMeta.total_pages);
    const recoveryKey = `${state.scope}|${selectedStoreCode ?? ""}|${state.page}|${maxPages}|${activePageMeta.total}`;
    if (lastRecoveredPageKeyRef.current === recoveryKey) {
      return;
    }
    lastRecoveredPageKeyRef.current = recoveryKey;
    setPageRecoveryNotice({
      key: recoveryKey,
      message: `Requested page ${state.page} exceeds the ${maxPages.toLocaleString("en-US")} available ${maxPages === 1 ? "page" : "pages"} for ${activePageMeta.total.toLocaleString("en-US")} matching products. Showing page 1 instead.`,
    });
    updateUrlState({ page: 1 }, { replace: true });
  }, [
    isOutOfRangePage,
    activePageMeta,
    state.scope,
    state.page,
    selectedStoreCode,
    updateUrlState,
  ]);

  // Register active query's freshness & quality into ProvenanceDrawer
  useEffect(() => {
    if (isAllStores) {
      setPageProvenance({
        scopeLabel: "All Stores Catalog",
        cacheState: allStoresQuery.isFetching
          ? "fetching"
          : allStoresQuery.data
            ? allStoresQuery.isStale
              ? "stale"
              : "fresh"
            : "unavailable",
        lastApiFetchAt: allStoresQuery.dataUpdatedAt || null,
        quality: null,
        channelAvailabilities: [],
      });
      return;
    }

    const availabilities: ChannelAvailabilityEntry[] = [];
    if (unifiedQuery.data?.gsc_availability && capabilities.channels.hasGsc) {
      availabilities.push({
        label: "Organic Search (GSC)",
        availability: unifiedQuery.data.gsc_availability,
      });
    }
    if (unifiedQuery.data?.ga4_availability && capabilities.channels.hasGa4) {
      availabilities.push({
        label: "Behavioral (GA4)",
        availability: unifiedQuery.data.ga4_availability,
      });
    }
    if (unifiedQuery.data?.ads_availability && capabilities.channels.hasAds) {
      availabilities.push({
        label: "Paid Shopping (Google Ads)",
        availability: unifiedQuery.data.ads_availability,
      });
    }

    setPageProvenance({
      scopeLabel: selectedStoreCode
        ? `Products (${selectedStoreCode})`
        : "Products",
      cacheState: unifiedQuery.isFetching
        ? "fetching"
        : unifiedQuery.data
          ? unifiedQuery.isStale
            ? "stale"
            : "fresh"
          : "unavailable",
      lastApiFetchAt: unifiedQuery.dataUpdatedAt || null,
      lastSourceIngestionAt:
        unifiedQuery.data?.quality?.freshness.catalog_last_import_at ??
        capabilities.selectedSource?.last_import_at ??
        null,
      quality: unifiedQuery.data?.quality ?? null,
      channelAvailabilities: availabilities,
    });
  }, [
    isAllStores,
    selectedStoreCode,
    allStoresQuery.isFetching,
    allStoresQuery.data,
    allStoresQuery.isStale,
    allStoresQuery.dataUpdatedAt,
    unifiedQuery.isFetching,
    unifiedQuery.data,
    unifiedQuery.isStale,
    unifiedQuery.dataUpdatedAt,
    capabilities.channels.hasGsc,
    capabilities.channels.hasGa4,
    capabilities.channels.hasAds,
    capabilities.selectedSource?.last_import_at,
    setPageProvenance,
  ]);

  const handleSortChange = useCallback(
    (field: IntelligenceSortField) => {
      cancelPendingSearch();
      if (effectiveSortBy === field) {
        updateUrlState({
          sortBy: field,
          sortDir: effectiveSortDir === "desc" ? "asc" : "desc",
          page: 1,
        });
      } else {
        const defaultDir =
          field === "title" || field === "gsc_position" ? "asc" : "desc";
        updateUrlState({ sortBy: field, sortDir: defaultDir, page: 1 });
      }
    },
    [effectiveSortBy, effectiveSortDir, updateUrlState, cancelPendingSearch],
  );

  const currentReturnTo = `${location.pathname}${location.search}`;

  const buildDetailHref = useCallback(
    (canonicalProductId: number) =>
      buildHref(`/products/${canonicalProductId}`),
    [buildHref],
  );

  const buildDetailHrefForStore = useCallback(
    (canonicalProductId: number, sourceCode: string) =>
      buildHref(`/products/${canonicalProductId}`, {
        store: sourceCode,
        scope: "selected_store",
        gscProperty: null,
        ga4Property: null,
        adsAccount: null,
      }),
    [buildHref],
  );

  const handleApplyWorkflowPreset = useCallback(
    (preset: ExplorerWorkflowPreset) => {
      cancelPendingSearch();
      setPageRecoveryNotice(null);
      setFilterAdjustmentNote(null);
      setColumnPreset(preset.columnPreset);
      updateUrlState({
        assortment: preset.assortment,
        stock: preset.stock,
        metricFilters: [...preset.metricFilters],
        sortBy: preset.sortBy,
        sortDir: preset.sortDir,
        page: 1,
      });
    },
    [cancelPendingSearch, updateUrlState],
  );

  const handleStockFilterChange = useCallback(
    (val: string | null) => {
      cancelPendingSearch();
      setPageRecoveryNotice(null);
      const nextStock = val ?? null;
      const shouldResetInStockAssortment =
        !isAllStores &&
        state.assortment === "in_stock_now" &&
        (nextStock === "outofstock" || nextStock === "onbackorder");
      setFilterAdjustmentNote(
        shouldResetInStockAssortment
          ? `Assortment switched to All catalogue to show ${nextStock === "outofstock" ? "Out of stock" : "On backorder"} products.`
          : null,
      );
      updateUrlState({
        stock: nextStock,
        ...(shouldResetInStockAssortment
          ? { assortment: "all_catalogue" as AssortmentScope }
          : {}),
        page: 1,
      });
    },
    [cancelPendingSearch, isAllStores, state.assortment, updateUrlState],
  );

  const handleAssortmentChange = useCallback(
    (val: AssortmentScope) => {
      cancelPendingSearch();
      setPageRecoveryNotice(null);
      const shouldClearNonInStockFilter =
        val === "in_stock_now" &&
        (state.stock === "outofstock" || state.stock === "onbackorder");
      setFilterAdjustmentNote(
        shouldClearNonInStockFilter
          ? "Stock status filter cleared to match the In stock now assortment."
          : null,
      );
      updateUrlState({
        assortment: val,
        ...(shouldClearNonInStockFilter ? { stock: null } : {}),
        page: 1,
      });
    },
    [cancelPendingSearch, state.stock, updateUrlState],
  );

  const secondaryFilterCount =
    (state.category ? 1 : 0) +
    (state.stock ? 1 : 0) +
    (state.status ? 1 : 0) +
    (!isAllStores && state.assortment !== "all_catalogue" ? 1 : 0);

  const hasActiveFilters = Boolean(
    state.q ||
    state.category ||
    state.status ||
    state.stock ||
    (!isAllStores && state.assortment !== "all_catalogue") ||
    (!isAllStores && state.metricFilters.length > 0),
  );

  const handleClearFilters = () => {
    cancelPendingSearch();
    setSearchDraft("");
    setPageRecoveryNotice(null);
    setFilterAdjustmentNote(null);
    updateUrlState({
      q: "",
      category: null,
      status: null,
      stock: null,
      assortment: "all_catalogue",
      metricFilters: [],
      page: 1,
    });
  };

  const presetOptions = useMemo(() => {
    const opts: Array<{ label: string; value: ColumnPreset }> = [
      { label: "All", value: "all" },
      { label: "Commercial", value: "commercial" },
    ];
    if (capabilities.channels.hasGsc) opts.push({ label: "GSC", value: "gsc" });
    if (capabilities.channels.hasGa4) opts.push({ label: "GA4", value: "ga4" });
    if (capabilities.channels.hasAds) opts.push({ label: "Ads", value: "ads" });
    return opts;
  }, [
    capabilities.channels.hasGsc,
    capabilities.channels.hasGa4,
    capabilities.channels.hasAds,
  ]);

  if (capabilities.status === "loading") {
    return (
      <AnalyticalState
        kind="loading"
        title="Loading authorized store capabilities…"
        description="Checking store channels and catalog configuration for your active workspace."
      />
    );
  }

  if (capabilities.status === "no_sources") {
    return (
      <AnalyticalState
        kind="empty"
        title="No authorized catalog stores available"
        description="No catalog stores are available in your current workspace access scope."
      />
    );
  }

  const activeError = isAllStores
    ? allStoresQuery.isError
      ? translateApiError(allStoresQuery.error)
      : null
    : unifiedQuery.isError
      ? translateApiError(unifiedQuery.error)
      : null;

  const isLoading = isAllStores
    ? allStoresQuery.isPending
    : unifiedQuery.isPending;

  const quality = !isAllStores ? unifiedQuery.data?.quality : null;
  const showCurrencyMismatchBanner =
    !isAllStores &&
    quality !== null &&
    quality !== undefined &&
    (!quality.currency_compatible || quality.ads_currency_compatible === false);

  return (
    <Stack gap="md">
      {/* Workspace Header & Scope Switcher */}
      <Group justify="space-between" align="flex-end" wrap="wrap" gap="sm">
        <div>
          <Group gap="xs" mb={4} wrap="wrap" align="center">
            {returnOrigin.returnTo && (
              <Button
                component={Link}
                to={returnOrigin.returnTo}
                size="compact-xs"
                variant="subtle"
                leftSection={<ArrowLeft size={13} />}
              >
                Back to {returnOrigin.returnLabel ?? "Previous View"}
              </Button>
            )}
            <Title order={2} size="h2">
              Products
            </Title>
            {isAllStores ? (
              <SemanticPill tone="neutral">All Stores Catalog</SemanticPill>
            ) : capabilities.mode === "catalog_only" ? (
              <SemanticPill tone="neutral">
                Commercial Catalog Mode
              </SemanticPill>
            ) : (
              <SemanticPill tone="accent">
                {capabilities.selectedSource?.name}
              </SemanticPill>
            )}
          </Group>
          <Text size="xs" c="dimmed">
            {isAllStores
              ? "Cross-store catalog snapshot across authorized stores. Channel telemetry and cross-currency totals are excluded."
              : capabilities.mode === "catalog_only"
                ? "Commercial catalog snapshot for this store. No Organic Search, GA4, or Paid Shopping channels are configured."
                : "Browse catalog snapshots alongside Organic Search (GSC), Behavioral (GA4), and Paid Shopping (Ads) observations."}
          </Text>
        </div>

        <SegmentedControl
          aria-label="Products catalog scope"
          size="xs"
          value={state.scope}
          onChange={(val) => {
            cancelPendingSearch();
            setPageRecoveryNotice(null);
            updateUrlState({ scope: val as ProductsScope, page: 1 });
          }}
          data={[
            { label: "Selected Store", value: "selected_store" },
            { label: "All Stores Catalog", value: "all_stores" },
          ]}
        />
      </Group>

      {/* All Stores Explicit Boundary Banner */}
      {isAllStores && (
        <Alert
          role="note"
          title="Cross-Store Catalog Snapshot (Telemetry Excluded)"
          styles={{
            root: {
              backgroundColor: infoColors.bg,
              border: `1px solid ${infoColors.bd}`,
            },
            title: { color: infoColors.fg },
            message: { color: infoColors.fg },
          }}
        >
          <Text size="xs" style={{ color: infoColors.fg }}>
            Showing imported catalog identities and per-row store snapshot
            prices across authorized stores. Single-store categories, channel
            telemetry, and cross-currency totals are intentionally withheld.
            Select any product to inspect it inside its owning store.
          </Text>
        </Alert>
      )}

      {/* Out-of-Range Page Recovery Notice (F02) */}
      {pageRecoveryNotice && (
        <Alert
          role="status"
          withCloseButton
          closeButtonLabel="Dismiss page recovery notice"
          onClose={() => setPageRecoveryNotice(null)}
          title="Pagination recovered to page 1"
          styles={{
            root: {
              backgroundColor: warnColors.bg,
              border: `1px solid ${warnColors.bd}`,
            },
            title: { color: warnColors.fg },
            message: { color: warnColors.fg },
          }}
        >
          <Text size="xs" style={{ color: warnColors.fg }}>
            {pageRecoveryNotice.message}
          </Text>
        </Alert>
      )}

      {/* Currency Mismatch Disclosure (F04) */}
      {showCurrencyMismatchBanner && quality && (
        <Alert
          role="status"
          title="Currency Mismatch — Incompatible Monetary Metrics Withheld"
          styles={{
            root: {
              backgroundColor: warnColors.bg,
              border: `1px solid ${warnColors.bd}`,
            },
            title: { color: warnColors.fg },
            message: { color: warnColors.fg },
          }}
        >
          <Stack gap={2}>
            {!quality.currency_compatible && (
              <Text size="xs" style={{ color: warnColors.fg }}>
                Selected GA4 property reports in{" "}
                <strong>{quality.ga4_currency ?? "unknown"}</strong> while
                catalog prices are in{" "}
                <strong>{quality.catalog_currency}</strong>. GA4 Item Revenue is
                withheld to prevent cross-currency misinterpretation.
              </Text>
            )}
            {quality.ads_currency_compatible === false && (
              <Text size="xs" style={{ color: warnColors.fg }}>
                Selected Google Ads account reports in{" "}
                <strong>{quality.ads_currency ?? "unknown"}</strong> while
                catalog prices are in{" "}
                <strong>{quality.catalog_currency}</strong>. Paid Shopping
                monetary values are withheld.
              </Text>
            )}
          </Stack>
        </Alert>
      )}

      {/* Filter Toolbar */}
      <Paper withBorder p="sm">
        <Stack gap="xs">
          {/* Primary Row: Search, Explicit Sort (19 fields), Mobile Filters Toggle & Reset */}
          <Group gap="xs" wrap="wrap" align="flex-end">
            <TextInput
              aria-label="Search products by title, SKU, or external ID"
              placeholder="Search title, SKU, or ID…"
              size="xs"
              w={{ base: "100%", sm: 240 }}
              value={searchDraft}
              onChange={(e) => handleSearchInputChange(e.currentTarget.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  commitSearchNow(searchDraft, { replace: true });
                }
              }}
              leftSection={<Search size={14} />}
              rightSection={
                searchDraft ? (
                  <Button
                    size="compact-xs"
                    variant="subtle"
                    p={2}
                    aria-label="Clear search query"
                    onClick={() => commitSearchNow("", { replace: true })}
                  >
                    <X size={13} />
                  </Button>
                ) : null
              }
            />

            {!isAllStores && (
              <Group gap={4} wrap="nowrap" align="center">
                <NativeSelect
                  aria-label="Sort products by"
                  size="xs"
                  w={{ base: 185, sm: 195 }}
                  value={effectiveSortBy}
                  onChange={(e) => {
                    const field = e.currentTarget
                      .value as IntelligenceSortField;
                    cancelPendingSearch();
                    setPageRecoveryNotice(null);
                    const defaultDir =
                      field === "title" || field === "gsc_position"
                        ? "asc"
                        : "desc";
                    updateUrlState({
                      sortBy: field,
                      sortDir: defaultDir,
                      page: 1,
                    });
                  }}
                  data={sortSelectData}
                />
                <ActionIcon
                  size="sm"
                  variant="default"
                  title={`Sort direction: ${formatSortDirectionLabel(effectiveSortBy, effectiveSortDir)}. Click to reverse.`}
                  aria-label={`Reverse sort direction (currently ${formatSortDirectionLabel(effectiveSortBy, effectiveSortDir)})`}
                  onClick={() => {
                    cancelPendingSearch();
                    setPageRecoveryNotice(null);
                    updateUrlState({
                      sortBy: effectiveSortBy,
                      sortDir: effectiveSortDir === "desc" ? "asc" : "desc",
                      page: 1,
                    });
                  }}
                >
                  {effectiveSortDir === "desc" ? (
                    <ArrowDown size={13} />
                  ) : (
                    <ArrowUp size={13} />
                  )}
                </ActionIcon>
              </Group>
            )}

            {isMobileViewport && (
              <Button
                size="xs"
                variant={
                  mobileFiltersOpen || secondaryFilterCount > 0
                    ? "light"
                    : "default"
                }
                leftSection={<Filter size={13} />}
                aria-expanded={mobileFiltersOpen}
                onClick={() => setMobileFiltersOpen((v) => !v)}
              >
                Filters
                {secondaryFilterCount > 0 ? ` (${secondaryFilterCount})` : ""}
              </Button>
            )}

            {hasActiveFilters && (
              <Button
                size="xs"
                variant="subtle"
                leftSection={<RotateCcw size={13} />}
                onClick={handleClearFilters}
              >
                Clear filters
              </Button>
            )}
          </Group>

          {/* Secondary Filters & Commercial Workflow Presets (collapsible on mobile only) */}
          {(!isMobileViewport || mobileFiltersOpen) && (
            <Stack gap="xs">
              <Group gap="xs" wrap="wrap" align="flex-end">
                {!isAllStores && (
                  <Select
                    aria-label="Filter by category"
                    placeholder="All categories"
                    size="xs"
                    w={{ base: "100%", sm: 240 }}
                    clearable
                    searchable
                    value={state.category}
                    onChange={(val) => {
                      cancelPendingSearch();
                      setPageRecoveryNotice(null);
                      updateUrlState({ category: val ?? null, page: 1 });
                    }}
                    data={categorySelectData}
                  />
                )}

                <Select
                  aria-label="Filter by stock status"
                  placeholder="All stock"
                  size="xs"
                  w={{ base: "48%", sm: 140 }}
                  clearable
                  value={state.stock}
                  onChange={handleStockFilterChange}
                  data={STOCK_OPTIONS}
                />

                <Select
                  aria-label="Filter by publish status"
                  placeholder="All statuses"
                  size="xs"
                  w={{ base: "48%", sm: 140 }}
                  clearable
                  value={state.status}
                  onChange={(val) => {
                    cancelPendingSearch();
                    setPageRecoveryNotice(null);
                    updateUrlState({ status: val ?? null, page: 1 });
                  }}
                  data={STATUS_OPTIONS}
                />

                {!isAllStores && capabilities.channels.ga4.length > 1 && (
                  <Select
                    aria-label="GA4 property"
                    size="xs"
                    w={{ base: "100%", sm: 260 }}
                    value={boundGa4.active?.property_code ?? null}
                    onChange={(val) => {
                      cancelPendingSearch();
                      setPageRecoveryNotice(null);
                      updateUrlState({ ga4Property: val ?? null, page: 1 });
                    }}
                    data={capabilities.channels.ga4.map((p) => ({
                      value: p.property_code,
                      label: formatPropertyOptionLabel(p),
                    }))}
                  />
                )}
              </Group>

              {!isAllStores && (
                <Group gap="xs" wrap="wrap" align="center">
                  <Text size="xs" fw={600} c="dimmed">
                    Assortment:
                  </Text>
                  <SegmentedControl
                    size="xs"
                    aria-label="Product assortment scope"
                    value={state.assortment}
                    onChange={(val) =>
                      handleAssortmentChange(val as AssortmentScope)
                    }
                    data={[
                      { label: "All catalogue", value: "all_catalogue" },
                      { label: "In stock now", value: "in_stock_now" },
                      {
                        label: "Observed in period",
                        value: "observed_in_period",
                      },
                    ]}
                  />
                </Group>
              )}

              {!isAllStores && (
                <ExplorerWorkflowPresetBar
                  capabilities={capabilities}
                  assortment={state.assortment}
                  stock={state.stock}
                  metricFilters={state.metricFilters}
                  sortBy={effectiveSortBy}
                  sortDir={effectiveSortDir}
                  onApplyPreset={handleApplyWorkflowPreset}
                />
              )}
            </Stack>
          )}

          {/* Composable Metric Filters & Editable Active Chips (Always Accessible) */}
          {!isAllStores && (
            <ExplorerMetricFilterBar
              capabilities={capabilities}
              currency={unifiedQuery.data?.quality?.catalog_currency ?? "EUR"}
              activeFilters={state.metricFilters}
              hideClearAll={hasActiveFilters}
              onChangeFilters={(nextFilters) => {
                cancelPendingSearch();
                setPageRecoveryNotice(null);
                updateUrlState({ metricFilters: nextFilters, page: 1 });
              }}
            />
          )}

          {filterAdjustmentNote && (
            <Text size="xs" c="dimmed" role="status">
              {filterAdjustmentNote}
            </Text>
          )}

          {!isAllStores && (
            <Text size="xs" c="dimmed">
              Snapshot price &amp; stock reflect the latest catalog import;
              channel metrics reflect the selected window ({state.dateFrom} →{" "}
              {state.dateTo}).
            </Text>
          )}

          {/* Column Visibility Presets & Result Summary */}
          <Group justify="space-between" align="center" wrap="wrap" gap="xs">
            <Group gap="xs" wrap="wrap">
              {!isAllStores && presetOptions.length > 2 && (
                <SegmentedControl
                  aria-label="Column visibility preset"
                  size="xs"
                  value={columnPreset}
                  onChange={(val) => setColumnPreset(val as ColumnPreset)}
                  data={presetOptions}
                />
              )}
              {!isAllStores && quality?.ambiguous_identities_present && (
                <UnstyledButton
                  type="button"
                  onClick={() => openProvenance()}
                  aria-label="Inspect ambiguous SKU details in provenance drawer"
                  style={{ display: "inline-flex", alignItems: "center" }}
                >
                  <SemanticPill tone="warn">
                    Ambiguous SKUs present — view details
                  </SemanticPill>
                </UnstyledButton>
              )}
            </Group>

            <Group gap="xs" wrap="wrap">
              {!isAllStores && unifiedQuery.data && (
                <Text size="xs" c="dimmed" className="pip-tabular">
                  {unifiedQuery.data.total.toLocaleString("en-US")} matching
                  products · sorted by{" "}
                  <strong>{formatSortFieldLabel(effectiveSortBy)}</strong> (
                  {formatSortDirectionLabel(effectiveSortBy, effectiveSortDir)})
                </Text>
              )}
              {isAllStores && allStoresQuery.data && (
                <Text size="xs" c="dimmed" className="pip-tabular">
                  {allStoresQuery.data.total.toLocaleString("en-US")} catalog
                  records across {allStoresQuery.data.sources.length} stores
                </Text>
              )}
            </Group>
          </Group>
        </Stack>
      </Paper>

      {/* Contextual Comparison Selection Tray (Selected Store only, 1-5 products) */}
      {!isAllStores && state.compareIds.length > 0 && (
        <ComparisonSelectionTray
          selectedIds={state.compareIds}
          metadataById={selectedMetaById}
          compareHref={compareSelectedHref}
          returnTo={currentReturnTo}
          onRemove={handleRemoveCompareId}
          onClearAll={handleClearCompareIds}
        />
      )}

      {/* Main Table / State Container */}
      <Paper withBorder p="sm">
        {activeError ? (
          <AnalyticalState
            kind={
              activeError.kind === "unauthorized" ||
              activeError.kind === "forbidden"
                ? "unauthorized"
                : "error"
            }
            title={
              isAllStores
                ? "Unable to load All Stores Catalog"
                : "Unable to load store product intelligence"
            }
            error={activeError}
            actionLabel="Retry API request"
            onAction={() => {
              if (isAllStores) {
                void allStoresQuery.refetch();
              } else {
                void unifiedQuery.refetch();
              }
            }}
          />
        ) : isLoading || isOutOfRangePage ? (
          <AnalyticalState
            kind="loading"
            title={
              isOutOfRangePage
                ? "Recovering valid page…"
                : isAllStores
                  ? "Loading cross-store catalog…"
                  : `Loading products for ${capabilities.selectedSource?.name ?? selectedStoreCode}…`
            }
            description={
              isOutOfRangePage
                ? "The requested page is beyond the available result count; returning to page 1."
                : "Loading product snapshot and channel metrics for your active reporting window."
            }
          />
        ) : isAllStores ? (
          allStoresQuery.data && allStoresQuery.data.items.length > 0 ? (
            <Stack gap="xs">
              <AllStoresCatalogTable
                items={allStoresQuery.data.items}
                buildDetailHrefForStore={buildDetailHrefForStore}
                returnTo={currentReturnTo}
              />
              <ProductPaginationBar
                page={allStoresQuery.data.page}
                pageSize={allStoresQuery.data.page_size}
                total={allStoresQuery.data.total}
                totalPages={allStoresQuery.data.total_pages}
                onPageChange={(nextPage) => {
                  setPageRecoveryNotice(null);
                  updateUrlState({ page: nextPage });
                }}
                onPageSizeChange={(nextSize) => {
                  setPageRecoveryNotice(null);
                  updateUrlState({ pageSize: nextSize, page: 1 });
                }}
                disabled={allStoresQuery.isFetching}
              />
            </Stack>
          ) : (
            <AnalyticalState
              kind="empty"
              title="No matching catalog products"
              description="No products across authorized stores matched your current search or filter criteria."
              actionLabel={hasActiveFilters ? "Clear filters" : undefined}
              onAction={hasActiveFilters ? handleClearFilters : undefined}
            />
          )
        ) : unifiedQuery.data && unifiedQuery.data.items.length > 0 ? (
          <Stack gap="xs" aria-busy={unifiedQuery.isPlaceholderData}>
            {unifiedQuery.isPlaceholderData && (
              <Group gap="xs" role="status" aria-live="polite">
                <Text size="xs" c="dimmed" fw={500}>
                  Updating results…
                </Text>
              </Group>
            )}
            <div
              style={
                unifiedQuery.isPlaceholderData
                  ? {
                      opacity: 0.55,
                      pointerEvents: "none",
                      transition: "opacity 120ms ease",
                    }
                  : undefined
              }
            >
              <SelectedStoreProductsTable
                items={unifiedQuery.data.items}
                capabilities={capabilities}
                columnPreset={columnPreset}
                sortBy={effectiveSortBy}
                sortDir={effectiveSortDir}
                onSortChange={handleSortChange}
                buildDetailHref={buildDetailHref}
                returnTo={currentReturnTo}
                gscAvailability={unifiedQuery.data.gsc_availability}
                ga4Availability={unifiedQuery.data.ga4_availability}
                adsAvailability={unifiedQuery.data.ads_availability}
                quality={unifiedQuery.data.quality}
                onInspectProvenance={openProvenance}
                selectedCompareIds={state.compareIds}
                onToggleCompareId={handleToggleCompareId}
                priceTaxBasis={activeSourceOption?.price_tax_basis}
                priceTaxBasisProvenance={
                  activeSourceOption?.price_tax_basis_provenance
                }
              />
            </div>
            <ProductPaginationBar
              page={unifiedQuery.data.page}
              pageSize={unifiedQuery.data.page_size}
              total={unifiedQuery.data.total}
              totalPages={unifiedQuery.data.total_pages}
              onPageChange={(nextPage) => {
                setPageRecoveryNotice(null);
                updateUrlState({ page: nextPage });
              }}
              onPageSizeChange={(nextSize) => {
                setPageRecoveryNotice(null);
                updateUrlState({ pageSize: nextSize, page: 1 });
              }}
              disabled={unifiedQuery.isFetching}
            />
          </Stack>
        ) : (
          <AnalyticalState
            kind="empty"
            title="No matching products in this store"
            description={`No products in ${capabilities.selectedSource?.name ?? selectedStoreCode} matched your current filters.`}
            actionLabel={hasActiveFilters ? "Clear filters" : undefined}
            onAction={hasActiveFilters ? handleClearFilters : undefined}
          />
        )}
      </Paper>
    </Stack>
  );
}
