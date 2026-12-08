import {
  Alert,
  Button,
  Group,
  Paper,
  SegmentedControl,
  Select,
  Stack,
  Text,
  Title,
  useComputedColorScheme,
} from "@mantine/core";
import { ArrowLeft, Info } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useOutletContext } from "react-router";
import {
  type ComparisonProductTarget,
  type MetricRegistryEntry,
  type UnifiedProductListItem,
  categoryOptionKey,
  normalizeCategoryOptions,
  resolveCategoryFilterPayload,
} from "../api/intelligence";
import { formatPropertyOptionLabel } from "../api/intelligenceFormat";
import { AnalyticalState } from "../components/analytical/AnalyticalState";
import type { ChannelAvailabilityEntry } from "../components/analytical/ProvenanceDrawer";
import { SemanticPill } from "../components/analytical/SemanticPill";
import { CohortBenchmarkPanel } from "../components/compare/CohortBenchmarkPanel";
import { CompareCoverageAndQualityStrip } from "../components/compare/CompareCoverageAndQualityStrip";
import {
  CompareMetricGroupControls,
  type MetricSelectionPreset,
} from "../components/compare/CompareMetricGroupControls";
import { PeriodComparisonPanel } from "../components/compare/PeriodComparisonPanel";
import { ProductComparisonPanel } from "../components/compare/ProductComparisonPanel";
import type { PipShellOutletContext } from "../components/layout/PipAppShell";
import { resolveBoundProperty } from "../domain/capabilities";
import {
  type MetricSourceGroup,
  filterDefinitionsByCapabilities,
  selectContextualCoreMetricIds,
} from "../domain/comparisonPresentation";
import { translateApiError } from "../query/errorTranslation";
import {
  useCohortComparisonQuery,
  usePeriodComparisonQuery,
  useProductComparisonQuery,
} from "../query/useComparisonQueries";
import { useUnifiedProductDetailQuery } from "../query/useProductQueries";
import {
  type CompareMode,
  MAX_COMPARE_PRODUCTS,
  type UrlCohortType,
} from "../routing/urlState";
import { getSemanticToneColors } from "../theme/pipTheme";

export function ComparePage() {
  const { capabilities, urlState, openProvenance, setPageProvenance } =
    useOutletContext<PipShellOutletContext>();
  const location = useLocation();
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";
  const warnColors = getSemanticToneColors("warn", dark);

  const { state, updateUrlState, buildHref, returnOrigin } = urlState;
  const selectedStoreCode =
    capabilities.status === "ready"
      ? (capabilities.selectedSource?.code ?? null)
      : null;
  const storeName =
    capabilities.selectedSource?.name ?? selectedStoreCode ?? "Active Store";

  // Detect store switches while a comparison selection existed and surface explicit notice
  const prevStoreRef = useRef<string | null>(selectedStoreCode);
  const prevHadSelectionRef = useRef<boolean>(
    state.compareIds.length > 0 || state.compareTarget !== null,
  );
  const [storeSwitchNotice, setStoreSwitchNotice] = useState<string | null>(
    null,
  );

  useEffect(() => {
    if (
      prevStoreRef.current &&
      selectedStoreCode &&
      prevStoreRef.current !== selectedStoreCode &&
      prevHadSelectionRef.current
    ) {
      setStoreSwitchNotice(
        `Cleared previous-store comparison selection after switching from '${prevStoreRef.current}' to '${selectedStoreCode}' to prevent cross-store or cross-currency mixing.`,
      );
    }
    prevStoreRef.current = selectedStoreCode;
    prevHadSelectionRef.current =
      state.compareIds.length > 0 || state.compareTarget !== null;
  }, [selectedStoreCode, state.compareIds.length, state.compareTarget]);

  // Metric group visibility controls (shared across all 3 modes)
  const [metricPreset, setMetricPreset] =
    useState<MetricSelectionPreset>("core");
  const [activeGroups, setActiveGroups] = useState<MetricSourceGroup[]>([
    "woocommerce",
    "gsc",
    "ga4",
    "google_ads",
  ]);

  // Cohort-defining parameters live in validated URL state (A3)
  const cohortType: UrlCohortType = state.cohortType;
  const excludeTarget = state.excludeTarget;
  const [cohortCatRecoveryNotice, setCohortCatRecoveryNotice] = useState<
    string | null
  >(null);

  const boundGsc = useMemo(
    () => resolveBoundProperty(capabilities.channels.gsc, state.gscProperty),
    [capabilities.channels.gsc, state.gscProperty],
  );
  const boundGa4 = useMemo(
    () => resolveBoundProperty(capabilities.channels.ga4, state.ga4Property),
    [capabilities.channels.ga4, state.ga4Property],
  );
  const boundAds = useMemo(
    () => resolveBoundProperty(capabilities.channels.ads, state.adsAccount),
    [capabilities.channels.ads, state.adsAccount],
  );

  const activeMode = state.compareMode;
  // A2: Bind sourceProductId validation to the ACTUAL target for the active mode
  // (never let a stale `target` param shadow `ids[0]` in products mode).
  const actualMemberTargetId =
    activeMode === "products"
      ? (state.compareIds[0] ?? null)
      : state.compareTarget;
  const needsMemberValidation =
    state.sourceProductId !== null && actualMemberTargetId !== null;

  // Fetch target detail when Cohort needs category options OR sourceProductId needs validation
  const targetDetailQuery = useUnifiedProductDetailQuery({
    canonicalProductId:
      (activeMode === "cohort" && state.compareTarget !== null) ||
      needsMemberValidation
        ? actualMemberTargetId
        : null,
    sourceCode: selectedStoreCode,
    enabled:
      capabilities.status === "ready" &&
      Boolean(selectedStoreCode) &&
      actualMemberTargetId !== null &&
      (activeMode === "cohort" || needsMemberValidation),
  });

  const sameStoreConfirmedMembers = useMemo(() => {
    if (!targetDetailQuery.data || !selectedStoreCode) return [];
    return targetDetailQuery.data.confirmed_members.filter(
      (m) => m.source_code === selectedStoreCode,
    );
  }, [targetDetailQuery.data, selectedStoreCode]);

  const matchedSameStoreMember = useMemo(() => {
    if (!state.sourceProductId || !sameStoreConfirmedMembers.length) {
      return null;
    }
    return (
      sameStoreConfirmedMembers.find(
        (m) => m.source_product_id === state.sourceProductId,
      ) ?? null
    );
  }, [state.sourceProductId, sameStoreConfirmedMembers]);

  const matchedCrossStoreMember = useMemo(() => {
    if (
      !state.sourceProductId ||
      !targetDetailQuery.data ||
      !selectedStoreCode ||
      matchedSameStoreMember
    ) {
      return null;
    }
    return (
      targetDetailQuery.data.confirmed_members.find(
        (m) =>
          m.source_product_id === state.sourceProductId &&
          m.source_code !== selectedStoreCode,
      ) ?? null
    );
  }, [
    state.sourceProductId,
    targetDetailQuery.data,
    selectedStoreCode,
    matchedSameStoreMember,
  ]);

  // A2: Reject invalid/cross-store sourceProductId explicitly; never fall back silently
  const memberScopeBlocked =
    needsMemberValidation &&
    !targetDetailQuery.isPending &&
    !targetDetailQuery.isError &&
    Boolean(targetDetailQuery.data) &&
    matchedSameStoreMember === null;

  const memberScopeError = needsMemberValidation && targetDetailQuery.isError;

  const memberScopeAllowed =
    !needsMemberValidation ||
    (!targetDetailQuery.isPending &&
      !targetDetailQuery.isError &&
      matchedSameStoreMember !== null);

  const validatedMemberId = matchedSameStoreMember?.source_product_id ?? null;

  // Resolve target product's assigned category options for cohort benchmarking
  const targetCategoryOptions = useMemo(() => {
    if (!targetDetailQuery.data) return [];
    return normalizeCategoryOptions(
      targetDetailQuery.data.category_options,
      targetDetailQuery.data.categories,
    );
  }, [targetDetailQuery.data]);

  const selectedCohortCategoryKey = useMemo(() => {
    if (targetCategoryOptions.length === 0) return null;
    const validKeys = new Set(targetCategoryOptions.map(categoryOptionKey));
    if (state.cohortCategory && validKeys.has(state.cohortCategory)) {
      return state.cohortCategory;
    }
    const firstOpt = targetCategoryOptions[0];
    return firstOpt ? categoryOptionKey(firstOpt) : null;
  }, [targetCategoryOptions, state.cohortCategory]);

  // Reconcile an obsolete/unassigned cohortCat URL param against the target's real categories
  useEffect(() => {
    if (
      activeMode !== "cohort" ||
      cohortType !== "same_category" ||
      !targetDetailQuery.data ||
      !state.cohortCategory
    ) {
      return;
    }
    const validKeys = new Set(targetCategoryOptions.map(categoryOptionKey));
    if (!validKeys.has(state.cohortCategory)) {
      setCohortCatRecoveryNotice(
        `Requested cohort category '${state.cohortCategory}' is not assigned to this target product; recovered to its first valid category.`,
      );
      updateUrlState({ cohortCategory: null }, { replace: true });
    }
  }, [
    activeMode,
    cohortType,
    targetDetailQuery.data,
    targetCategoryOptions,
    state.cohortCategory,
    updateUrlState,
  ]);

  // Build targets for Product Comparison (2-5 same-store products)
  const productTargets = useMemo<ComparisonProductTarget[]>(
    () =>
      state.compareIds.map((id, idx) => ({
        canonical_product_id: id,
        source_product_id: idx === 0 ? validatedMemberId : null,
      })),
    [state.compareIds, validatedMemberId],
  );

  // 1. Product-to-Product Comparison Query
  const productsCompareQuery = useProductComparisonQuery({
    sourceCode: selectedStoreCode,
    targets: productTargets,
    dateFrom: state.dateFrom,
    dateTo: state.dateTo,
    gscPropertyCode: boundGsc.active?.property_code ?? null,
    ga4PropertyCode: boundGa4.active?.property_code ?? null,
    adsAccountCode: boundAds.active?.property_code ?? null,
    enabled:
      capabilities.status === "ready" &&
      activeMode === "products" &&
      memberScopeAllowed &&
      productTargets.length >= 2,
  });

  // 2. Period Comparison Query
  const periodTargetId = state.compareTarget;
  const periodTargets = useMemo<ComparisonProductTarget[]>(
    () =>
      periodTargetId
        ? [
            {
              canonical_product_id: periodTargetId,
              source_product_id: validatedMemberId,
            },
          ]
        : [],
    [periodTargetId, validatedMemberId],
  );

  const periodsCompareQuery = usePeriodComparisonQuery({
    sourceCode: selectedStoreCode,
    targets: periodTargets,
    dateFrom: state.dateFrom,
    dateTo: state.dateTo,
    gscPropertyCode: boundGsc.active?.property_code ?? null,
    ga4PropertyCode: boundGa4.active?.property_code ?? null,
    adsAccountCode: boundAds.active?.property_code ?? null,
    enabled:
      capabilities.status === "ready" &&
      activeMode === "periods" &&
      memberScopeAllowed &&
      periodTargets.length >= 1,
  });

  // 3. Cohort Benchmark Query (waits for target detail when same_category needs category disambiguation)
  const cohortTargetId = state.compareTarget;
  const resolvedCohortCat = useMemo(
    () => resolveCategoryFilterPayload(selectedCohortCategoryKey ?? ""),
    [selectedCohortCategoryKey],
  );
  const cohortFilters = useMemo(() => {
    if (cohortType === "same_category") {
      if (resolvedCohortCat.external_category_id) {
        return { external_category_id: resolvedCohortCat.external_category_id };
      }
      if (resolvedCohortCat.category_name) {
        return { category_name: resolvedCohortCat.category_name };
      }
      return undefined;
    }
    return { status: "publish" };
  }, [cohortType, resolvedCohortCat]);

  const sameCategoryReady =
    cohortType !== "same_category" ||
    (Boolean(targetDetailQuery.data) &&
      (targetCategoryOptions.length <= 1 ||
        Boolean(selectedCohortCategoryKey)));

  const cohortCompareQuery = useCohortComparisonQuery({
    sourceCode: selectedStoreCode,
    target: cohortTargetId
      ? {
          canonical_product_id: cohortTargetId,
          source_product_id: validatedMemberId,
        }
      : null,
    cohortType,
    filters: cohortFilters,
    excludeTarget,
    dateFrom: state.dateFrom,
    dateTo: state.dateTo,
    gscPropertyCode: boundGsc.active?.property_code ?? null,
    ga4PropertyCode: boundGa4.active?.property_code ?? null,
    adsAccountCode: boundAds.active?.property_code ?? null,
    enabled:
      capabilities.status === "ready" &&
      activeMode === "cohort" &&
      memberScopeAllowed &&
      sameCategoryReady &&
      cohortTargetId !== null,
  });

  // Resolve backend METRIC_REGISTRY definitions for active mode
  const rawDefinitions = useMemo<MetricRegistryEntry[]>(() => {
    if (activeMode === "products") {
      return productsCompareQuery.data?.metric_definitions ?? [];
    }
    if (activeMode === "periods") {
      return periodsCompareQuery.data?.metric_definitions ?? [];
    }
    return cohortCompareQuery.data?.metric_definitions ?? [];
  }, [
    activeMode,
    productsCompareQuery.data?.metric_definitions,
    periodsCompareQuery.data?.metric_definitions,
    cohortCompareQuery.data?.metric_definitions,
  ]);

  const eligibleDefinitions = useMemo(
    () => filterDefinitionsByCapabilities(rawDefinitions, capabilities),
    [rawDefinitions, capabilities],
  );

  const visibleDefinitions = useMemo(() => {
    if (eligibleDefinitions.length === 0) return [];
    if (metricPreset === "all") return eligibleDefinitions;
    if (metricPreset === "core") {
      const coreIds = new Set(
        selectContextualCoreMetricIds(eligibleDefinitions, capabilities),
      );
      return eligibleDefinitions.filter((d) => coreIds.has(d.metric_id));
    }
    const groupSet = new Set(activeGroups);
    const filtered = eligibleDefinitions.filter((d) =>
      groupSet.has(d.source_system),
    );
    return filtered.length > 0 ? filtered : eligibleDefinitions;
  }, [eligibleDefinitions, capabilities, metricPreset, activeGroups]);

  // Register active comparison provenance (including real WindowCoverageReport & AnalyticalQuality)
  useEffect(() => {
    if (activeMode === "products") {
      const data = productsCompareQuery.data;
      const availabilities: ChannelAvailabilityEntry[] = [];
      const firstProd = data?.products[0];
      if (firstProd?.current.gsc_availability && capabilities.channels.hasGsc) {
        availabilities.push({
          label: "Organic Search (GSC)",
          availability: firstProd.current.gsc_availability,
        });
      }
      if (firstProd?.current.ga4_availability && capabilities.channels.hasGa4) {
        availabilities.push({
          label: "Behavioral (GA4)",
          availability: firstProd.current.ga4_availability,
        });
      }
      if (firstProd?.current.ads_availability && capabilities.channels.hasAds) {
        availabilities.push({
          label: "Paid Shopping (Google Ads)",
          availability: firstProd.current.ads_availability,
        });
      }
      setPageProvenance({
        scopeLabel:
          state.compareIds.length >= 2
            ? `Product Comparison (${state.compareIds.length} products)`
            : "Product Comparison",
        cacheState: productsCompareQuery.isFetching
          ? "fetching"
          : data
            ? productsCompareQuery.isStale
              ? "stale"
              : "fresh"
            : "unavailable",
        lastApiFetchAt: productsCompareQuery.dataUpdatedAt || null,
        lastSourceIngestionAt:
          data?.quality.freshness.catalog_last_import_at ??
          capabilities.selectedSource?.last_import_at ??
          null,
        windowCoverage: data?.window_coverage ?? null,
        quality: data?.quality ?? null,
        channelAvailabilities: availabilities,
      });
      return;
    }

    if (activeMode === "periods") {
      const data = periodsCompareQuery.data;
      setPageProvenance({
        scopeLabel: periodTargetId
          ? `Period Comparison (Product #${periodTargetId})`
          : "Period Comparison",
        cacheState: periodsCompareQuery.isFetching
          ? "fetching"
          : data
            ? periodsCompareQuery.isStale
              ? "stale"
              : "fresh"
            : "unavailable",
        lastApiFetchAt: periodsCompareQuery.dataUpdatedAt || null,
        lastSourceIngestionAt:
          data?.current_quality.freshness.catalog_last_import_at ??
          capabilities.selectedSource?.last_import_at ??
          null,
        windowCoverage: data?.current_window_coverage ?? null,
        quality: data?.current_quality ?? null,
        channelAvailabilities: [],
      });
      return;
    }

    const data = cohortCompareQuery.data;
    const availabilities: ChannelAvailabilityEntry[] = [];
    if (data?.gsc_availability && capabilities.channels.hasGsc) {
      availabilities.push({
        label: "Organic Search (GSC)",
        availability: data.gsc_availability,
      });
    }
    if (data?.ga4_availability && capabilities.channels.hasGa4) {
      availabilities.push({
        label: "Behavioral (GA4)",
        availability: data.ga4_availability,
      });
    }
    if (data?.ads_availability && capabilities.channels.hasAds) {
      availabilities.push({
        label: "Paid Shopping (Google Ads)",
        availability: data.ads_availability,
      });
    }
    setPageProvenance({
      scopeLabel: cohortTargetId
        ? `Cohort Benchmark (Product #${cohortTargetId})`
        : "Cohort Benchmark",
      cacheState: cohortCompareQuery.isFetching
        ? "fetching"
        : data
          ? cohortCompareQuery.isStale
            ? "stale"
            : "fresh"
          : "unavailable",
      lastApiFetchAt: cohortCompareQuery.dataUpdatedAt || null,
      lastSourceIngestionAt:
        data?.quality.freshness.catalog_last_import_at ??
        capabilities.selectedSource?.last_import_at ??
        null,
      windowCoverage: data?.window_coverage ?? null,
      quality: data?.quality ?? null,
      channelAvailabilities: availabilities,
    });
  }, [
    activeMode,
    state.compareIds.length,
    periodTargetId,
    cohortTargetId,
    productsCompareQuery.data,
    productsCompareQuery.isFetching,
    productsCompareQuery.isStale,
    productsCompareQuery.dataUpdatedAt,
    periodsCompareQuery.data,
    periodsCompareQuery.isFetching,
    periodsCompareQuery.isStale,
    periodsCompareQuery.dataUpdatedAt,
    cohortCompareQuery.data,
    cohortCompareQuery.isFetching,
    cohortCompareQuery.isStale,
    cohortCompareQuery.dataUpdatedAt,
    capabilities.channels.hasGsc,
    capabilities.channels.hasGa4,
    capabilities.channels.hasAds,
    capabilities.selectedSource?.last_import_at,
    setPageProvenance,
  ]);

  const handleModeChange = useCallback(
    (nextMode: CompareMode) => {
      if (nextMode === "products") {
        const nextIds =
          state.compareIds.length > 0
            ? state.compareIds
            : state.compareTarget
              ? [state.compareTarget]
              : [];
        updateUrlState({ compareMode: "products", compareIds: nextIds });
      } else {
        const nextTarget = state.compareTarget ?? state.compareIds[0] ?? null;
        updateUrlState({ compareMode: nextMode, compareTarget: nextTarget });
      }
    },
    [state.compareIds, state.compareTarget, updateUrlState],
  );

  const handleAddProduct = useCallback(
    (item: UnifiedProductListItem) => {
      updateUrlState((current) => {
        if (current.compareIds.includes(item.canonical_product_id)) return {};
        if (current.compareIds.length >= MAX_COMPARE_PRODUCTS) return {};
        return {
          compareMode: "products",
          compareIds: [...current.compareIds, item.canonical_product_id],
        };
      });
    },
    [updateUrlState],
  );

  const handleRemoveCompareId = useCallback(
    (id: number) => {
      updateUrlState((current) => ({
        compareIds: current.compareIds.filter((x) => x !== id),
      }));
    },
    [updateUrlState],
  );

  const handleSelectTarget = useCallback(
    (item: UnifiedProductListItem) => {
      setCohortCatRecoveryNotice(null);
      updateUrlState({
        compareTarget: item.canonical_product_id,
        sourceProductId: null,
        cohortCategory: null,
      });
    },
    [updateUrlState],
  );

  const handleCohortTypeChange = useCallback(
    (nextType: UrlCohortType) => {
      setCohortCatRecoveryNotice(null);
      updateUrlState({
        cohortType: nextType,
        ...(nextType === "filtered_catalog" ? { cohortCategory: null } : {}),
      });
    },
    [updateUrlState],
  );

  const handleCohortCategoryChange = useCallback(
    (nextKey: string | null) => {
      setCohortCatRecoveryNotice(null);
      updateUrlState({ cohortCategory: nextKey });
    },
    [updateUrlState],
  );

  const handleExcludeTargetChange = useCallback(
    (nextExclude: boolean) => {
      updateUrlState({ excludeTarget: nextExclude });
    },
    [updateUrlState],
  );

  const handleToggleGroup = useCallback((group: MetricSourceGroup) => {
    setMetricPreset("custom");
    setActiveGroups((prev) =>
      prev.includes(group)
        ? prev.length > 1
          ? prev.filter((g) => g !== group)
          : prev
        : [...prev, group],
    );
  }, []);

  const backHref = returnOrigin.returnTo ?? buildHref("/products");
  const backLabel = returnOrigin.returnLabel ?? "Products";
  const currentCompareHref = `${location.pathname}${location.search}`;
  const productsBrowseHref = buildHref("/products", {
    compareIds: state.compareIds,
  });
  const buildDetailHref = useCallback(
    (canonicalId: number) => buildHref(`/products/${canonicalId}`),
    [buildHref],
  );

  if (capabilities.status === "loading") {
    return (
      <AnalyticalState
        kind="loading"
        title="Loading authorized store capabilities…"
        description="Resolving store channel bindings before initializing comparison workspace."
      />
    );
  }

  if (capabilities.status === "no_sources" || !selectedStoreCode) {
    return (
      <AnalyticalState
        kind="empty"
        title="No authorized catalog stores available"
        description="Comparison requires an authorized single-store catalog context."
      />
    );
  }

  const activeWindowCoverage =
    activeMode === "products"
      ? productsCompareQuery.data?.window_coverage
      : activeMode === "periods"
        ? periodsCompareQuery.data?.current_window_coverage
        : cohortCompareQuery.data?.window_coverage;

  const secondaryWindowCoverage =
    activeMode === "periods"
      ? periodsCompareQuery.data?.previous_window_coverage
      : null;

  const activeQuality =
    activeMode === "products"
      ? productsCompareQuery.data?.quality
      : activeMode === "periods"
        ? periodsCompareQuery.data?.current_quality
        : cohortCompareQuery.data?.quality;

  const secondaryQuality =
    activeMode === "periods"
      ? (periodsCompareQuery.data?.previous_quality ?? null)
      : null;

  // A4: Separate direct limitations affecting displayed products/metrics from
  // general store-wide source diagnostics so core results stay high on the page.
  const directWarnings: string[] = [];
  const secondaryDiagnostics: string[] = [];

  if (activeMode === "products" && productsCompareQuery.data) {
    const withheldSkus = new Set<string>();
    for (const p of productsCompareQuery.data.products) {
      if (
        p.current.ambiguous_sku_withheld ||
        p.current.ads_ambiguous_sku_withheld
      ) {
        withheldSkus.add(p.sku ?? `#${p.external_id}`);
      }
    }
    if (withheldSkus.size > 0) {
      directWarnings.push(
        `Displayed product SKU(s) (${[...withheldSkus].join(", ")}) have duplicate-SKU collisions — GA4 and/or Google Ads observations are withheld for those items.`,
      );
    }
    for (const n of productsCompareQuery.data.quality
      .ambiguous_identity_notes) {
      secondaryDiagnostics.push(n);
    }
  } else if (activeMode === "periods" && periodsCompareQuery.data) {
    const targetEntry = periodsCompareQuery.data.products[0];
    if (
      targetEntry &&
      (targetEntry.current.ambiguous_sku_withheld ||
        targetEntry.current.ads_ambiguous_sku_withheld ||
        targetEntry.previous.ambiguous_sku_withheld ||
        targetEntry.previous.ads_ambiguous_sku_withheld)
    ) {
      directWarnings.push(
        `Target SKU (${targetEntry.sku ?? `#${targetEntry.external_id}`}) has duplicate-SKU collisions — GA4 and/or Google Ads observations are withheld.`,
      );
    }
    for (const n of periodsCompareQuery.data.current_quality
      .ambiguous_identity_notes) {
      secondaryDiagnostics.push(n);
    }
    for (const n of periodsCompareQuery.data.previous_quality
      .ambiguous_identity_notes) {
      if (!secondaryDiagnostics.includes(n)) {
        secondaryDiagnostics.push(n);
      }
    }
  } else if (activeMode === "cohort" && cohortCompareQuery.data) {
    const cohortData = cohortCompareQuery.data;
    if (
      cohortData.target.current.ambiguous_sku_withheld ||
      cohortData.target.current.ads_ambiguous_sku_withheld
    ) {
      directWarnings.push(
        `Target SKU (${cohortData.target.sku ?? `#${cohortData.target.external_id}`}) has duplicate-SKU collisions — target GA4/Ads values are withheld.`,
      );
    }
    const insufficientCount = visibleDefinitions.filter((def) => {
      const m = cohortData.distributions.find(
        (x) => x.metric_id === def.metric_id,
      );
      return Boolean(m && (m.insufficient_evidence || m.observed_count < 3));
    }).length;
    if (insufficientCount > 0) {
      directWarnings.push(
        `${insufficientCount} displayed metric(s) have fewer than 3 observed peers — percentiles and quartile bands are withheld.`,
      );
    }
    for (const r of cohortData.insufficient_evidence_reasons) {
      secondaryDiagnostics.push(r);
    }
    for (const n of cohortData.quality.ambiguous_identity_notes) {
      if (!secondaryDiagnostics.includes(n)) {
        secondaryDiagnostics.push(n);
      }
    }
  }

  return (
    <Stack gap="sm">
      {/* Compact Header, Return Trail & Mode Switcher (A4: bring results higher) */}
      <Group justify="space-between" align="center" wrap="wrap" gap="xs">
        <Group gap="xs" align="center" wrap="wrap">
          <Button
            component={Link}
            to={backHref}
            size="compact-xs"
            variant="subtle"
            px={4}
            leftSection={<ArrowLeft size={14} />}
          >
            Back to {backLabel}
          </Button>
          <Title order={2} size="h3">
            Compare &amp; Cohort Benchmarking
          </Title>
          <SemanticPill tone="accent">{storeName}</SemanticPill>
        </Group>

        <Group gap="xs" wrap="wrap" align="center">
          <SegmentedControl
            aria-label="Comparison mode"
            size="xs"
            value={activeMode}
            onChange={(val) => handleModeChange(val as CompareMode)}
            data={[
              { label: "Product Comparison", value: "products" },
              { label: "Period Comparison", value: "periods" },
              { label: "Cohort Benchmark", value: "cohort" },
            ]}
          />
          {capabilities.channels.ga4.length > 1 && (
            <Select
              aria-label="GA4 property"
              size="xs"
              w={230}
              value={boundGa4.active?.property_code ?? null}
              onChange={(val) => updateUrlState({ ga4Property: val ?? null })}
              data={capabilities.channels.ga4.map((p) => ({
                value: p.property_code,
                label: formatPropertyOptionLabel(p),
              }))}
            />
          )}
          <Button
            size="xs"
            variant="default"
            leftSection={<Info size={14} />}
            onClick={() => openProvenance()}
          >
            Provenance &amp; Coverage
          </Button>
        </Group>
      </Group>

      {/* Store-Switch Selection Reconciliation Notice */}
      {storeSwitchNotice && (
        <Alert
          role="status"
          py="xs"
          px="sm"
          withCloseButton
          closeButtonLabel="Dismiss store switch notice"
          onClose={() => setStoreSwitchNotice(null)}
          title="Comparison selection cleared on store change"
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
            {storeSwitchNotice}
          </Text>
        </Alert>
      )}

      {/* Obsolete Cohort Category Recovery Notice */}
      {cohortCatRecoveryNotice && (
        <Alert
          role="status"
          py="xs"
          px="sm"
          withCloseButton
          closeButtonLabel="Dismiss cohort category recovery notice"
          onClose={() => setCohortCatRecoveryNotice(null)}
          title="Cohort category recovered"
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
            {cohortCatRecoveryNotice}
          </Text>
        </Alert>
      )}

      {/* A2: Strict sourceProductId Reconciliation State (no silent canonical fallback) */}
      {memberScopeBlocked && state.sourceProductId !== null && (
        <Alert
          role="alert"
          title="Invalid or cross-store product listing scope"
          styles={{
            root: {
              backgroundColor: warnColors.bg,
              border: `1px solid ${warnColors.bd}`,
            },
            title: { color: warnColors.fg },
            message: { color: warnColors.fg },
          }}
        >
          <Stack gap="xs">
            <Text size="xs" style={{ color: warnColors.fg }}>
              {matchedCrossStoreMember
                ? `Requested listing sourceProductId #${state.sourceProductId} belongs to store '${matchedCrossStoreMember.source_code}', not active store '${storeName}' (${selectedStoreCode}). Comparison request was blocked to prevent cross-store mixing or silent canonical fallback.`
                : `Requested listing sourceProductId #${state.sourceProductId} is not a confirmed member of canonical product #${actualMemberTargetId} in '${storeName}'. Comparison request was blocked rather than silently falling back to canonical-group scope.`}
            </Text>
            <Group gap="xs" wrap="wrap">
              <Button
                size="compact-xs"
                variant="default"
                onClick={() => updateUrlState({ sourceProductId: null })}
              >
                Use canonical product scope
              </Button>
              {sameStoreConfirmedMembers.map((m) => (
                <Button
                  key={m.source_product_id}
                  size="compact-xs"
                  variant="default"
                  onClick={() =>
                    updateUrlState({ sourceProductId: m.source_product_id })
                  }
                >
                  Use listing #{m.external_id} (member #{m.source_product_id})
                </Button>
              ))}
              <Button
                component={Link}
                to={productsBrowseHref}
                size="compact-xs"
                variant="subtle"
              >
                Return to Products
              </Button>
            </Group>
          </Stack>
        </Alert>
      )}

      {memberScopeError && (
        <AnalyticalState
          kind="error"
          title="Unable to verify requested product listing scope"
          error={translateApiError(targetDetailQuery.error)}
          actionLabel="Clear sourceProductId and use canonical scope"
          onAction={() => updateUrlState({ sourceProductId: null })}
        />
      )}

      {/* Shared Coverage Strip & Direct-vs-Secondary Limitations (A4) */}
      {!memberScopeBlocked && !memberScopeError && (
        <CompareCoverageAndQualityStrip
          windowCoverage={activeWindowCoverage}
          secondaryWindowCoverage={secondaryWindowCoverage}
          quality={activeQuality}
          secondaryQuality={secondaryQuality}
          capabilities={capabilities}
          directWarnings={directWarnings}
          secondaryDiagnostics={secondaryDiagnostics}
          onOpenProvenance={() => openProvenance()}
        />
      )}

      {/* Shared Contextual Metric Group Controls (when definitions are loaded) */}
      {!memberScopeBlocked &&
        !memberScopeError &&
        eligibleDefinitions.length > 0 && (
          <Paper withBorder px="sm" py={6}>
            <Stack gap={4}>
              <CompareMetricGroupControls
                capabilities={capabilities}
                preset={metricPreset}
                activeGroups={activeGroups}
                visibleMetricCount={visibleDefinitions.length}
                totalMetricCount={eligibleDefinitions.length}
                onSelectCore={() => setMetricPreset("core")}
                onSelectAll={() => setMetricPreset("all")}
                onToggleGroup={handleToggleGroup}
              />
              <Text size="xs" c="dimmed">
                Snapshot price &amp; stock reflect the latest catalog import;
                channel metrics reflect the selected reporting window (
                {state.dateFrom} → {state.dateTo}).
              </Text>
            </Stack>
          </Paper>
        )}

      {/* Mode Panels (blocked cleanly when sourceProductId is invalid) */}
      {!memberScopeBlocked &&
        !memberScopeError &&
        activeMode === "products" && (
          <ProductComparisonPanel
            sourceCode={selectedStoreCode}
            storeName={storeName}
            dateFrom={state.dateFrom}
            dateTo={state.dateTo}
            selectedIds={state.compareIds}
            data={productsCompareQuery.data}
            visibleDefinitions={visibleDefinitions}
            isLoading={
              productsCompareQuery.isPending ||
              (needsMemberValidation && targetDetailQuery.isPending)
            }
            error={
              productsCompareQuery.isError
                ? translateApiError(productsCompareQuery.error)
                : null
            }
            productsBrowseHref={productsBrowseHref}
            buildDetailHref={buildDetailHref}
            returnTo={currentCompareHref}
            onAddProduct={handleAddProduct}
            onRemoveId={handleRemoveCompareId}
            onClearAll={() =>
              updateUrlState({ compareIds: [], sourceProductId: null })
            }
            onRetry={() => void productsCompareQuery.refetch()}
            onInspectProvenance={openProvenance}
            priceTaxBasis={capabilities.selectedSource?.price_tax_basis}
          />
        )}

      {!memberScopeBlocked && !memberScopeError && activeMode === "periods" && (
        <PeriodComparisonPanel
          sourceCode={selectedStoreCode}
          storeName={storeName}
          dateFrom={state.dateFrom}
          dateTo={state.dateTo}
          targetId={periodTargetId}
          targetDetail={targetDetailQuery.data}
          data={periodsCompareQuery.data}
          visibleDefinitions={visibleDefinitions}
          isLoading={
            periodsCompareQuery.isPending ||
            (needsMemberValidation && targetDetailQuery.isPending)
          }
          error={
            periodsCompareQuery.isError
              ? translateApiError(periodsCompareQuery.error)
              : null
          }
          productsBrowseHref={productsBrowseHref}
          buildDetailHref={buildDetailHref}
          returnTo={currentCompareHref}
          onSelectTarget={handleSelectTarget}
          onClearTarget={() =>
            updateUrlState({ compareTarget: null, sourceProductId: null })
          }
          onRetry={() => void periodsCompareQuery.refetch()}
          onInspectProvenance={openProvenance}
          priceTaxBasis={capabilities.selectedSource?.price_tax_basis}
        />
      )}

      {!memberScopeBlocked && !memberScopeError && activeMode === "cohort" && (
        <CohortBenchmarkPanel
          sourceCode={selectedStoreCode}
          storeName={storeName}
          dateFrom={state.dateFrom}
          dateTo={state.dateTo}
          targetId={cohortTargetId}
          targetDetail={targetDetailQuery.data}
          cohortType={cohortType}
          selectedCategoryKey={selectedCohortCategoryKey}
          targetCategoryOptions={targetCategoryOptions}
          excludeTarget={excludeTarget}
          data={cohortCompareQuery.data}
          visibleDefinitions={visibleDefinitions}
          isLoading={
            cohortCompareQuery.isPending ||
            (cohortType === "same_category" && targetDetailQuery.isPending) ||
            (needsMemberValidation && targetDetailQuery.isPending)
          }
          error={
            targetDetailQuery.isError
              ? translateApiError(targetDetailQuery.error)
              : cohortCompareQuery.isError
                ? translateApiError(cohortCompareQuery.error)
                : null
          }
          productsBrowseHref={productsBrowseHref}
          buildDetailHref={buildDetailHref}
          returnTo={currentCompareHref}
          onSelectTarget={handleSelectTarget}
          onClearTarget={() =>
            updateUrlState({
              compareTarget: null,
              sourceProductId: null,
              cohortCategory: null,
            })
          }
          onCohortTypeChange={handleCohortTypeChange}
          onCategoryChange={handleCohortCategoryChange}
          onExcludeTargetChange={handleExcludeTargetChange}
          onRetry={() => {
            if (targetDetailQuery.isError) {
              void targetDetailQuery.refetch();
            } else {
              void cohortCompareQuery.refetch();
            }
          }}
          onInspectProvenance={openProvenance}
          priceTaxBasis={capabilities.selectedSource?.price_tax_basis}
        />
      )}
    </Stack>
  );
}
