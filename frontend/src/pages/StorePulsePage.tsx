import {
  Anchor,
  Box,
  Button,
  Group,
  Paper,
  SegmentedControl,
  SimpleGrid,
  Stack,
  Table,
  Text,
  Title,
  useComputedColorScheme,
} from "@mantine/core";
import { ArrowRight, Database, Package, Sparkles } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useLocation, useOutletContext } from "react-router";
import { AnalyticalState } from "../components/analytical/AnalyticalState";
import type { ChannelAvailabilityEntry } from "../components/analytical/ProvenanceDrawer";
import { SemanticPill } from "../components/analytical/SemanticPill";
import type { PipShellOutletContext } from "../components/layout/PipAppShell";
import { ProductThumbnail } from "../components/products/ProductThumbnail";
import {
  decodeHtmlEntities,
  formatAnalyticalValue,
  formatIngestionTimestamp,
  formatStockStatusLabel,
  getStockStatusTone,
} from "../domain/analyticalFormat";
import { resolveBoundProperty } from "../domain/capabilities";
import {
  type StorePulseAction,
  deriveStorePulseSignals,
  resolveResidualAdsSpend,
} from "../domain/storePulseSignals";
import { translateApiError } from "../query/errorTranslation";
import {
  useAdsSummaryQuery,
  useGa4SummaryQuery,
  useGscSummaryQuery,
} from "../query/useChannelQueries";
import { useUnifiedProductsQuery } from "../query/useProductQueries";
import {
  useIngestionSourcesQuery,
  useReconciliationSummaryQuery,
} from "../query/useStewardshipQueries";
import { getSemanticToneColors } from "../theme/pipTheme";

type SnapshotLens = "gsc" | "ga4" | "ads";

export function StorePulsePage() {
  const { capabilities, urlState, openProvenance, setPageProvenance } =
    useOutletContext<PipShellOutletContext>();
  const location = useLocation();
  const { state, buildHref } = urlState;

  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";
  const linkColor = dark ? "#93c5fd" : "#1d4ed8";
  const warnColors = getSemanticToneColors("warn", dark);
  const dangerColors = getSemanticToneColors("danger", dark);

  const selectedStoreCode =
    capabilities.status === "ready"
      ? (capabilities.selectedSource?.code ?? null)
      : null;
  const storeName =
    capabilities.selectedSource?.name ?? selectedStoreCode ?? "Active Store";

  const isMultiChannel =
    capabilities.status === "ready" && capabilities.mode === "multi_channel";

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

  // Bounded parallel TanStack Query fan-out reusing shared channel/product/stewardship keys
  const gscSummaryQuery = useGscSummaryQuery({
    propertyCode: boundGsc.active?.property_code ?? null,
    dateFrom: state.dateFrom,
    dateTo: state.dateTo,
    enabled: isMultiChannel && Boolean(boundGsc.active),
  });

  const ga4SummaryQuery = useGa4SummaryQuery({
    propertyCode: boundGa4.active?.property_code ?? null,
    dateFrom: state.dateFrom,
    dateTo: state.dateTo,
    enabled: isMultiChannel && Boolean(boundGa4.active),
  });

  const adsSummaryQuery = useAdsSummaryQuery({
    accountCode: boundAds.active?.property_code ?? null,
    dateFrom: state.dateFrom,
    dateTo: state.dateTo,
    enabled: isMultiChannel && Boolean(boundAds.active),
  });

  const topOrganicQuery = useUnifiedProductsQuery({
    sourceCode: selectedStoreCode ?? "",
    dateFrom: state.dateFrom,
    dateTo: state.dateTo,
    ga4PropertyCode: boundGa4.active?.property_code ?? null,
    adsAccountCode: boundAds.active?.property_code ?? null,
    sortBy: "gsc_clicks",
    sortDir: "desc",
    page: 1,
    pageSize: 5,
    enabled: isMultiChannel && Boolean(selectedStoreCode),
  });

  const topGa4ProductsQuery = useUnifiedProductsQuery({
    sourceCode: selectedStoreCode ?? "",
    dateFrom: state.dateFrom,
    dateTo: state.dateTo,
    ga4PropertyCode: boundGa4.active?.property_code ?? null,
    adsAccountCode: boundAds.active?.property_code ?? null,
    sortBy: "ga4_items_viewed",
    sortDir: "desc",
    page: 1,
    pageSize: 5,
    enabled:
      isMultiChannel && Boolean(selectedStoreCode) && Boolean(boundGa4.active),
  });

  const topAdsProductsQuery = useUnifiedProductsQuery({
    sourceCode: selectedStoreCode ?? "",
    dateFrom: state.dateFrom,
    dateTo: state.dateTo,
    ga4PropertyCode: boundGa4.active?.property_code ?? null,
    adsAccountCode: boundAds.active?.property_code ?? null,
    sortBy: "ads_cost",
    sortDir: "desc",
    page: 1,
    pageSize: 5,
    enabled:
      isMultiChannel && Boolean(selectedStoreCode) && Boolean(boundAds.active),
  });

  const sourcesQuery = useIngestionSourcesQuery(
    capabilities.status === "ready",
  );
  const reconciliationQuery = useReconciliationSummaryQuery(
    capabilities.status === "ready",
  );

  const activeStoreSource = useMemo(() => {
    if (!sourcesQuery.data || !selectedStoreCode) return null;
    return sourcesQuery.data.find((s) => s.code === selectedStoreCode) ?? null;
  }, [sourcesQuery.data, selectedStoreCode]);

  const failedSourcesCount = useMemo(() => {
    if (!sourcesQuery.data) return 0;
    return sourcesQuery.data.filter((s) => s.last_run_status === "failed")
      .length;
  }, [sourcesQuery.data]);

  const catalogCurrency = useMemo(() => {
    const firstCurrency = topOrganicQuery.data?.items.find(
      (i) => i.currency,
    )?.currency;
    return firstCurrency ?? "EUR";
  }, [topOrganicQuery.data]);

  const availableLenses = useMemo<SnapshotLens[]>(() => {
    const list: SnapshotLens[] = [];
    if (capabilities.channels.hasGsc) list.push("gsc");
    if (capabilities.channels.hasGa4) list.push("ga4");
    if (capabilities.channels.hasAds) list.push("ads");
    return list;
  }, [
    capabilities.channels.hasGsc,
    capabilities.channels.hasGa4,
    capabilities.channels.hasAds,
  ]);

  const [selectedLens, setSelectedLens] = useState<SnapshotLens>("gsc");
  const activeLens: SnapshotLens = availableLenses.includes(selectedLens)
    ? selectedLens
    : (availableLenses[0] ?? "gsc");

  // Push page-level freshness & channel availability into ProvenanceDrawer
  useEffect(() => {
    if (!isMultiChannel) {
      setPageProvenance({
        scopeLabel: `Store Pulse · ${storeName} (Commercial Catalog Mode)`,
        lastSourceIngestionAt:
          activeStoreSource?.last_run_at ??
          capabilities.selectedSource?.last_import_at ??
          null,
      });
      return;
    }

    const avail: ChannelAvailabilityEntry[] = [];
    if (
      topOrganicQuery.data?.gsc_availability &&
      capabilities.channels.hasGsc
    ) {
      avail.push({
        label: `GSC (${gscSummaryQuery.data?.display_name ?? boundGsc.active?.display_name ?? "Organic"})`,
        availability: topOrganicQuery.data.gsc_availability,
      });
    }
    if (
      topOrganicQuery.data?.ga4_availability &&
      capabilities.channels.hasGa4
    ) {
      avail.push({
        label: `GA4 (${ga4SummaryQuery.data?.display_name ?? boundGa4.active?.display_name ?? "Behavioral"})`,
        availability: topOrganicQuery.data.ga4_availability,
      });
    }
    if (
      topOrganicQuery.data?.ads_availability &&
      capabilities.channels.hasAds
    ) {
      avail.push({
        label: `Google Ads (${adsSummaryQuery.data?.display_name ?? boundAds.active?.display_name ?? "Paid Ads"})`,
        availability: topOrganicQuery.data.ads_availability,
      });
    }

    const latestFetch = Math.max(
      gscSummaryQuery.dataUpdatedAt || 0,
      ga4SummaryQuery.dataUpdatedAt || 0,
      adsSummaryQuery.dataUpdatedAt || 0,
      topOrganicQuery.dataUpdatedAt || 0,
    );

    setPageProvenance({
      scopeLabel: `Store Pulse · ${storeName}`,
      lastApiFetchAt: latestFetch > 0 ? latestFetch : null,
      lastSourceIngestionAt:
        activeStoreSource?.last_run_at ??
        capabilities.selectedSource?.last_import_at ??
        null,
      windowCoverage: null,
      quality: topOrganicQuery.data?.quality ?? null,
      channelAvailabilities: avail,
    });
  }, [
    isMultiChannel,
    storeName,
    activeStoreSource?.last_run_at,
    capabilities.selectedSource?.last_import_at,
    capabilities.channels.hasGsc,
    capabilities.channels.hasGa4,
    capabilities.channels.hasAds,
    boundGsc.active?.display_name,
    boundGa4.active?.display_name,
    boundAds.active?.display_name,
    gscSummaryQuery.data?.display_name,
    gscSummaryQuery.dataUpdatedAt,
    ga4SummaryQuery.data?.display_name,
    ga4SummaryQuery.dataUpdatedAt,
    adsSummaryQuery.data?.display_name,
    adsSummaryQuery.dataUpdatedAt,
    topOrganicQuery.data,
    topOrganicQuery.dataUpdatedAt,
    setPageProvenance,
  ]);

  const currentPulseHref = `${location.pathname}${location.search}`;
  const pulseReturnState = useMemo(
    () => ({
      returnTo: currentPulseHref,
      returnLabel: "Store Pulse",
    }),
    [currentPulseHref],
  );

  const resolveActionHref = useCallback(
    (action: StorePulseAction): string | null => {
      switch (action.target.kind) {
        case "product_detail":
          return buildHref(`/products/${action.target.canonicalId}`);
        case "products_search":
          return buildHref("/products", {
            q: action.target.q,
            page: 1,
            scope: "selected_store",
          });
        case "channel":
          return buildHref(`/channels/${action.target.channel}`, {
            channelView: action.target.view ?? "products",
            matchStatus: action.target.matchStatus ?? null,
            channelSort: action.target.sortBy ?? null,
            q: "",
            page: 1,
          });
        case "stewardship":
          return buildHref("/stewardship", {
            candStatus: action.target.candStatus ?? null,
            q: action.target.q ?? "",
            page: 1,
          });
        case "provenance":
          return null;
      }
    },
    [buildHref],
  );

  const signals = useMemo(
    () =>
      deriveStorePulseSignals({
        catalogCurrency,
        dateFrom: state.dateFrom,
        dateTo: state.dateTo,
        hasGsc: capabilities.channels.hasGsc,
        hasGa4: capabilities.channels.hasGa4,
        hasAds: capabilities.channels.hasAds,
        gscSummary: gscSummaryQuery.data,
        ga4Summary: ga4SummaryQuery.data,
        adsSummary: adsSummaryQuery.data,
        topOrganicProducts: topOrganicQuery.data?.items,
        topGa4Products: topGa4ProductsQuery.data?.items,
        topAdsProducts: topAdsProductsQuery.data?.items,
        quality: topOrganicQuery.data?.quality,
        reconciliationSummary: reconciliationQuery.data,
        activeStoreSource,
        failedSourcesCount,
      }),
    [
      catalogCurrency,
      state.dateFrom,
      state.dateTo,
      capabilities.channels.hasGsc,
      capabilities.channels.hasGa4,
      capabilities.channels.hasAds,
      gscSummaryQuery.data,
      ga4SummaryQuery.data,
      adsSummaryQuery.data,
      topOrganicQuery.data,
      topGa4ProductsQuery.data,
      topAdsProductsQuery.data,
      reconciliationQuery.data,
      activeStoreSource,
      failedSourcesCount,
    ],
  );

  if (capabilities.status === "loading") {
    return (
      <AnalyticalState
        kind="loading"
        title="Loading store pulse…"
        description="Resolving authorized store capabilities and channel summaries."
      />
    );
  }

  if (capabilities.status === "no_sources" || !selectedStoreCode) {
    return (
      <AnalyticalState
        kind="empty"
        title="No authorized catalog stores available"
        description="Store Pulse requires an authorized store context."
      />
    );
  }

  // Catalog-only mode: never display empty telemetry cards or fabricated analytics
  if (capabilities.mode === "catalog_only") {
    const productCount =
      activeStoreSource?.product_count ??
      capabilities.selectedSource?.product_count ??
      0;
    const pendingCandidates = reconciliationQuery.data?.pending_candidates ?? 0;

    return (
      <Stack gap="md">
        <Group justify="space-between" align="center" wrap="wrap">
          <Group gap="xs" align="center">
            <Title order={2} size="h3">
              Store Pulse
            </Title>
            <SemanticPill tone="neutral">{storeName}</SemanticPill>
            <SemanticPill tone="neutral">Commercial Catalog Mode</SemanticPill>
          </Group>
        </Group>

        <Paper withBorder p="lg">
          <Stack gap="sm">
            <Group gap="xs">
              <Package size={18} />
              <Title order={3} size="h4">
                No analytical telemetry configured for {storeName}
              </Title>
            </Group>
            <Text size="sm" c="dimmed">
              This store currently has no configured Google Search Console, GA4,
              or Google Ads properties. Store Pulse does not render empty
              telemetry cards or fabricated estimates. You can audit catalog
              snapshots, inspect canonical identity, or review cross-store
              reconciliation directly below.
            </Text>

            <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="sm" mt="xs">
              <Paper withBorder p="sm">
                <Text size="xs" c="dimmed" fw={600}>
                  Catalog Snapshot Products
                </Text>
                <Text size="xl" fw={700} className="pip-tabular" mt={2}>
                  {formatAnalyticalValue(productCount, "count")}
                </Text>
                <Text size="xs" c="dimmed" mt={2}>
                  Last catalog sync:{" "}
                  {formatIngestionTimestamp(
                    activeStoreSource?.last_run_at ??
                      capabilities.selectedSource?.last_import_at ??
                      null,
                  )}
                </Text>
              </Paper>

              <Paper withBorder p="sm">
                <Text size="xs" c="dimmed" fw={600}>
                  Pending Cross-Store Candidates
                </Text>
                <Text size="xl" fw={700} className="pip-tabular" mt={2}>
                  {reconciliationQuery.isPending
                    ? "…"
                    : formatAnalyticalValue(pendingCandidates, "count")}
                </Text>
                <Text size="xs" c="dimmed" mt={2}>
                  Auditable CLI reconciliation queue
                </Text>
              </Paper>

              <Paper withBorder p="sm">
                <Text size="xs" c="dimmed" fw={600}>
                  Configured Telemetry Channels
                </Text>
                <Text size="xl" fw={700} className="pip-tabular" mt={2}>
                  0
                </Text>
                <Text size="xs" c="dimmed" mt={2}>
                  Adapts automatically when properties are bound
                </Text>
              </Paper>
            </SimpleGrid>

            <Group gap="sm" mt="xs" wrap="wrap">
              <Button
                component={Link}
                to={buildHref("/products", { scope: "selected_store" })}
                size="xs"
                rightSection={<ArrowRight size={14} />}
              >
                Open Store Catalog
              </Button>
              <Button
                component={Link}
                to={buildHref("/products", { scope: "all_stores" })}
                size="xs"
                variant="default"
              >
                Open All Stores Catalog
              </Button>
              <Button
                component={Link}
                to={buildHref("/stewardship", {
                  candStatus: pendingCandidates > 0 ? "pending" : null,
                })}
                state={pulseReturnState}
                size="xs"
                variant="default"
                leftSection={<Database size={14} />}
              >
                Open Data Stewardship
              </Button>
            </Group>
          </Stack>
        </Paper>
      </Stack>
    );
  }

  const coreError =
    topOrganicQuery.isError &&
    (!capabilities.channels.hasGsc || gscSummaryQuery.isError) &&
    (!capabilities.channels.hasGa4 || ga4SummaryQuery.isError) &&
    (!capabilities.channels.hasAds || adsSummaryQuery.isError)
      ? translateApiError(topOrganicQuery.error)
      : null;

  if (coreError) {
    return (
      <AnalyticalState
        kind="error"
        title={coreError.title}
        error={coreError}
        actionLabel="Retry API requests"
        onAction={() => {
          void topOrganicQuery.refetch();
          if (capabilities.channels.hasGsc) void gscSummaryQuery.refetch();
          if (capabilities.channels.hasGa4) void ga4SummaryQuery.refetch();
          if (capabilities.channels.hasAds) void adsSummaryQuery.refetch();
        }}
      />
    );
  }

  const ga4CurrencyMismatch =
    ga4SummaryQuery.data != null &&
    ga4SummaryQuery.data.currency_code.toUpperCase() !==
      catalogCurrency.toUpperCase();

  const residualAdsSpend = adsSummaryQuery.data
    ? resolveResidualAdsSpend(adsSummaryQuery.data)
    : 0;

  const summaryCardCount =
    1 +
    (capabilities.channels.hasGsc ? 1 : 0) +
    (capabilities.channels.hasGa4 ? 1 : 0) +
    (capabilities.channels.hasAds ? 1 : 0);

  return (
    <Stack gap="md">
      {/* Header Row */}
      <Group justify="space-between" align="center" wrap="wrap" gap="xs">
        <Group gap="xs" align="center" wrap="wrap">
          <Title order={2} size="h3">
            Store Pulse
          </Title>
          <SemanticPill tone="accent">{storeName}</SemanticPill>
          <Text size="xs" c="dimmed">
            Evidence-backed signals &amp; investigation launchpad
          </Text>
        </Group>
        <Group gap="xs">
          <Button
            component={Link}
            to={buildHref("/stewardship")}
            state={pulseReturnState}
            size="xs"
            variant="subtle"
            leftSection={<Database size={14} />}
          >
            Data Stewardship
          </Button>
        </Group>
      </Group>

      {/* Row 1: 4-Grain Observed Store Summary Strip (strictly separated grains) */}
      <SimpleGrid
        cols={{
          base: 1,
          sm: 2,
          lg: Math.min(4, Math.max(2, summaryCardCount)),
        }}
        spacing="sm"
      >
        {/* Grain 1: Catalog Snapshot */}
        <Paper withBorder p="sm">
          <Stack gap={6} justify="space-between" h="100%">
            <Stack gap={2}>
              <Group justify="space-between" gap="xs">
                <Text size="xs" fw={600} c="dimmed">
                  Catalog Snapshot
                </Text>
                <SemanticPill tone="neutral">{catalogCurrency}</SemanticPill>
              </Group>
              <Text size="xl" fw={700} className="pip-tabular">
                {topOrganicQuery.isPending
                  ? "…"
                  : `${formatAnalyticalValue(topOrganicQuery.data?.total ?? activeStoreSource?.product_count ?? capabilities.selectedSource?.product_count ?? 0, "count")} products`}
              </Text>
              <Text size="xs" c="dimmed">
                Point-in-time WooCommerce sync:{" "}
                {formatIngestionTimestamp(
                  activeStoreSource?.last_run_at ??
                    capabilities.selectedSource?.last_import_at ??
                    null,
                )}
              </Text>
            </Stack>
            <Anchor
              component={Link}
              to={buildHref("/products", { scope: "selected_store" })}
              state={pulseReturnState}
              size="xs"
              fw={600}
              style={{ color: linkColor }}
            >
              Browse Products →
            </Anchor>
          </Stack>
        </Paper>

        {/* Grain 2: Organic Search (GSC) */}
        {capabilities.channels.hasGsc && (
          <Paper withBorder p="sm">
            <Stack gap={6} justify="space-between" h="100%">
              <Stack gap={2}>
                <Group justify="space-between" gap="xs">
                  <Text size="xs" fw={600} c="dimmed">
                    Organic Search (GSC)
                  </Text>
                  <SemanticPill tone="neutral">Page/Day</SemanticPill>
                </Group>
                <Text size="xl" fw={700} className="pip-tabular">
                  {gscSummaryQuery.isPending
                    ? "…"
                    : gscSummaryQuery.data
                      ? `${formatAnalyticalValue(gscSummaryQuery.data.total_clicks, "count")} clicks`
                      : "—"}
                </Text>
                <Text size="xs" c="dimmed" className="pip-tabular">
                  {gscSummaryQuery.data
                    ? `${formatAnalyticalValue(gscSummaryQuery.data.total_impressions, "count")} impr · ${formatAnalyticalValue(gscSummaryQuery.data.ctr, "ratio")} CTR · ${gscSummaryQuery.data.matched_url_count}/${gscSummaryQuery.data.distinct_raw_urls} URLs matched`
                    : "Loading GSC summary…"}
                </Text>
              </Stack>
              <Anchor
                component={Link}
                to={buildHref("/channels/gsc", {
                  channelView: "products",
                  matchStatus: null,
                })}
                state={pulseReturnState}
                size="xs"
                fw={600}
                style={{ color: linkColor }}
              >
                Investigate GSC →
              </Anchor>
            </Stack>
          </Paper>
        )}

        {/* Grain 3: Behavioral (GA4) */}
        {capabilities.channels.hasGa4 && (
          <Paper withBorder p="sm">
            <Stack gap={6} justify="space-between" h="100%">
              <Stack gap={2}>
                <Group justify="space-between" gap="xs">
                  <Text size="xs" fw={600} c="dimmed">
                    Behavioral (GA4)
                  </Text>
                  {ga4SummaryQuery.data && (
                    <SemanticPill
                      tone={
                        ga4CurrencyMismatch ||
                        ga4SummaryQuery.data.lifecycle_status === "legacy"
                          ? "warn"
                          : "neutral"
                      }
                    >
                      {ga4SummaryQuery.data.currency_code}
                      {ga4SummaryQuery.data.lifecycle_status === "legacy"
                        ? " · Legacy"
                        : ""}
                    </SemanticPill>
                  )}
                </Group>
                <Text size="xl" fw={700} className="pip-tabular">
                  {ga4SummaryQuery.isPending
                    ? "…"
                    : ga4SummaryQuery.data
                      ? `${formatAnalyticalValue(ga4SummaryQuery.data.reported_totals.items_viewed, "count")} views`
                      : "—"}
                </Text>
                <Text size="xs" c="dimmed" className="pip-tabular">
                  {ga4SummaryQuery.data
                    ? ga4CurrencyMismatch
                      ? `${formatAnalyticalValue(ga4SummaryQuery.data.reported_totals.items_purchased, "count")} purchased · Item revenue withheld (${ga4SummaryQuery.data.currency_code} vs ${catalogCurrency})`
                      : `${formatAnalyticalValue(ga4SummaryQuery.data.reported_totals.items_purchased, "count")} purchased · ${formatAnalyticalValue(ga4SummaryQuery.data.reported_totals.item_revenue, "currency", ga4SummaryQuery.data.currency_code, true)} GA4 item rev (not Woo orders)`
                    : "Loading GA4 overview…"}
                </Text>
              </Stack>
              <Anchor
                component={Link}
                to={buildHref("/channels/ga4", {
                  channelView: "products",
                  matchStatus: null,
                })}
                state={pulseReturnState}
                size="xs"
                fw={600}
                style={{ color: linkColor }}
              >
                Investigate GA4 →
              </Anchor>
            </Stack>
          </Paper>
        )}

        {/* Grain 4: Paid Ads (Google Ads) */}
        {capabilities.channels.hasAds && (
          <Paper withBorder p="sm">
            <Stack gap={6} justify="space-between" h="100%">
              <Stack gap={2}>
                <Group justify="space-between" gap="xs">
                  <Text size="xs" fw={600} c="dimmed">
                    Paid Ads (Google Ads)
                  </Text>
                  {adsSummaryQuery.data && (
                    <SemanticPill tone="neutral">
                      {adsSummaryQuery.data.currency_code}
                    </SemanticPill>
                  )}
                </Group>
                <Text size="xl" fw={700} className="pip-tabular">
                  {adsSummaryQuery.isPending
                    ? "…"
                    : adsSummaryQuery.data
                      ? formatAnalyticalValue(
                          adsSummaryQuery.data.campaign_cost_eur,
                          "currency",
                          adsSummaryQuery.data.currency_code,
                          true,
                        )
                      : "—"}
                </Text>
                <Text size="xs" c="dimmed" className="pip-tabular">
                  {adsSummaryQuery.data
                    ? `Campaign total · Shopping ${formatAnalyticalValue(adsSummaryQuery.data.product_cost_eur, "currency", adsSummaryQuery.data.currency_code, true)} + Residual ${formatAnalyticalValue(residualAdsSpend.toFixed(2), "currency", adsSummaryQuery.data.currency_code, true)} · Campaign conv. value ${formatAnalyticalValue(adsSummaryQuery.data.campaign_conversions_value, "currency", adsSummaryQuery.data.currency_code, true)}`
                    : "Loading Ads summary…"}
                </Text>
              </Stack>
              <Anchor
                component={Link}
                to={buildHref("/channels/ads", {
                  channelView: "products",
                  matchStatus: null,
                })}
                state={pulseReturnState}
                size="xs"
                fw={600}
                style={{ color: linkColor }}
              >
                Investigate Ads →
              </Anchor>
            </Stack>
          </Paper>
        )}
      </SimpleGrid>

      {/* Row 2: Actionable Signals ("What Deserves Attention") */}
      <Stack gap="xs">
        <Group justify="space-between" align="center" wrap="wrap">
          <Group gap="xs">
            <Sparkles size={16} />
            <Title order={3} size="h4">
              Actionable Signals
            </Title>
            <SemanticPill tone="neutral">
              {signals.length} evidence-backed{" "}
              {signals.length === 1 ? "signal" : "signals"}
            </SemanticPill>
          </Group>
          <Text size="xs" c="dimmed">
            Transparent API observations only — no composite scores or
            cross-source revenue totals
          </Text>
        </Group>

        {signals.length === 0 ? (
          <Paper withBorder p="md">
            <Text size="sm" c="dimmed">
              {topOrganicQuery.isPending ||
              gscSummaryQuery.isPending ||
              ga4SummaryQuery.isPending ||
              adsSummaryQuery.isPending
                ? "Evaluating channel summaries and catalog identity signals…"
                : "No notable exceptions or active observations detected in this reporting window."}
            </Text>
          </Paper>
        ) : (
          <SimpleGrid cols={{ base: 1, lg: 2 }} spacing="sm">
            {signals.map((signal) => {
              const primaryHref = resolveActionHref(signal.primaryAction);
              const secondaryHref = signal.secondaryAction
                ? resolveActionHref(signal.secondaryAction)
                : null;
              const borderStyle =
                signal.tone === "danger"
                  ? { borderColor: dangerColors.bd }
                  : signal.tone === "warn"
                    ? { borderColor: warnColors.bd }
                    : undefined;

              return (
                <Paper
                  key={signal.id}
                  withBorder
                  p="sm"
                  style={borderStyle}
                  data-testid={`pulse-signal-${signal.id}`}
                >
                  <Stack gap="xs" justify="space-between" h="100%">
                    <Stack gap={6}>
                      <Group justify="space-between" gap="xs" wrap="nowrap">
                        <SemanticPill tone={signal.tone}>
                          {signal.categoryLabel}
                        </SemanticPill>
                      </Group>
                      <Text size="sm" fw={700}>
                        {signal.title}
                      </Text>
                      <Text size="xs" className="pip-tabular">
                        {signal.summary}
                      </Text>
                      <Text size="xs" c="dimmed">
                        <strong>Criterion:</strong> {signal.criterion}
                      </Text>
                      {signal.limitation && (
                        <Text size="xs" c="dimmed">
                          <strong>Limitation:</strong> {signal.limitation}
                        </Text>
                      )}
                    </Stack>

                    <Group gap="xs" wrap="wrap" pt={4}>
                      {primaryHref ? (
                        <Button
                          component={Link}
                          to={primaryHref}
                          state={pulseReturnState}
                          size="xs"
                          variant="light"
                          rightSection={<ArrowRight size={13} />}
                        >
                          {signal.primaryAction.label}
                        </Button>
                      ) : (
                        <Button
                          size="xs"
                          variant="light"
                          onClick={() => openProvenance()}
                        >
                          {signal.primaryAction.label}
                        </Button>
                      )}

                      {signal.secondaryAction &&
                        (secondaryHref ? (
                          <Button
                            component={Link}
                            to={secondaryHref}
                            state={pulseReturnState}
                            size="xs"
                            variant="subtle"
                          >
                            {signal.secondaryAction.label}
                          </Button>
                        ) : (
                          <Button
                            size="xs"
                            variant="subtle"
                            onClick={() => openProvenance()}
                          >
                            {signal.secondaryAction.label}
                          </Button>
                        ))}
                    </Group>
                  </Stack>
                </Paper>
              );
            })}
          </SimpleGrid>
        )}
      </Stack>

      {/* Row 3: Top Observed Products Snapshot (strictly isolated by source grain) */}
      {availableLenses.length > 0 && (
        <Paper withBorder p="sm">
          <Stack gap="sm">
            <Group justify="space-between" align="center" wrap="wrap" gap="xs">
              <Stack gap={2}>
                <Title order={3} size="h4">
                  Top Observed Products by Channel
                </Title>
                <Text size="xs" c="dimmed">
                  Server-ranked canonical products per source grain — Paid Ads
                  aggregates Shopping offers across all feeds for the selected
                  account
                </Text>
              </Stack>
              <SegmentedControl
                size="xs"
                aria-label="Top products channel lens"
                value={activeLens}
                onChange={(v) => setSelectedLens(v as SnapshotLens)}
                data={availableLenses.map((lens) => ({
                  value: lens,
                  label:
                    lens === "gsc"
                      ? "Organic (GSC Clicks)"
                      : lens === "ga4"
                        ? "Behavioral (GA4 Views)"
                        : "Paid Ads (Shopping Spend)",
                }))}
              />
            </Group>

            {activeLens === "gsc" && (
              <Box
                style={{ overflowX: "auto" }}
                tabIndex={0}
                role="region"
                aria-label="Top observed products by GSC clicks table"
              >
                <Table
                  miw={620}
                  striped
                  highlightOnHover
                  verticalSpacing="xs"
                  horizontalSpacing="sm"
                  aria-label="Top observed products by GSC clicks"
                >
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Product</Table.Th>
                      <Table.Th>Stock</Table.Th>
                      <Table.Th ta="right">GSC Clicks</Table.Th>
                      <Table.Th ta="right">Impressions</Table.Th>
                      <Table.Th ta="right">CTR</Table.Th>
                      <Table.Th ta="right">Next Action</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {(topOrganicQuery.data?.items ?? []).map((row) => (
                      <Table.Tr key={row.canonical_product_id}>
                        <Table.Td>
                          <Group gap="xs" wrap="nowrap" align="center">
                            <ProductThumbnail
                              src={row.primary_thumbnail_url}
                              size={32}
                              decorative
                              testId={`pulse-gsc-thumb-${row.canonical_product_id}`}
                            />
                            <Stack gap={1}>
                              <Anchor
                                component={Link}
                                to={buildHref(
                                  `/products/${row.canonical_product_id}`,
                                )}
                                state={pulseReturnState}
                                size="xs"
                                fw={600}
                                style={{ color: linkColor }}
                              >
                                {decodeHtmlEntities(row.canonical_title)}
                              </Anchor>
                              <Text size="xs" c="dimmed" ff="monospace">
                                {row.sku ?? `#${row.canonical_product_id}`}
                              </Text>
                            </Stack>
                          </Group>
                        </Table.Td>
                        <Table.Td>
                          <SemanticPill
                            tone={getStockStatusTone(row.stock_status)}
                          >
                            {formatStockStatusLabel(row.stock_status)}
                          </SemanticPill>
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {formatAnalyticalValue(row.gsc_clicks, "count")}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {formatAnalyticalValue(row.gsc_impressions, "count")}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {formatAnalyticalValue(row.gsc_ctr, "ratio")}
                        </Table.Td>
                        <Table.Td ta="right">
                          <Group gap="xs" justify="flex-end" wrap="nowrap">
                            <Anchor
                              component={Link}
                              to={buildHref(
                                `/products/${row.canonical_product_id}`,
                              )}
                              state={pulseReturnState}
                              size="xs"
                              fw={600}
                              style={{ color: linkColor }}
                            >
                              Inspect
                            </Anchor>
                            <Anchor
                              component={Link}
                              to={buildHref("/compare", {
                                compareMode: "cohort",
                                compareTarget: row.canonical_product_id,
                              })}
                              state={pulseReturnState}
                              size="xs"
                              style={{ color: linkColor }}
                            >
                              Cohort
                            </Anchor>
                          </Group>
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Box>
            )}

            {activeLens === "ga4" && (
              <Box
                style={{ overflowX: "auto" }}
                tabIndex={0}
                role="region"
                aria-label="Top observed products by GA4 items viewed table"
              >
                <Table
                  miw={620}
                  striped
                  highlightOnHover
                  verticalSpacing="xs"
                  horizontalSpacing="sm"
                  aria-label="Top observed products by GA4 items viewed"
                >
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Product</Table.Th>
                      <Table.Th ta="right">Items Viewed</Table.Th>
                      <Table.Th ta="right">Added to Cart</Table.Th>
                      <Table.Th ta="right">Purchased</Table.Th>
                      <Table.Th ta="right">
                        GA4 Item Revenue (
                        {ga4SummaryQuery.data?.currency_code ?? catalogCurrency}
                        )
                      </Table.Th>
                      <Table.Th ta="right">Next Action</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {(topGa4ProductsQuery.data?.items ?? [])
                      .filter(
                        (row) =>
                          row.ga4_items_viewed !== null &&
                          row.ga4_items_viewed !== undefined,
                      )
                      .map((row) => (
                        <Table.Tr key={row.canonical_product_id}>
                          <Table.Td>
                            <Group gap="xs" wrap="nowrap" align="center">
                              <ProductThumbnail
                                src={row.primary_thumbnail_url}
                                size={32}
                                decorative
                                testId={`pulse-ga4-thumb-${row.canonical_product_id}`}
                              />
                              <Stack gap={1}>
                                <Anchor
                                  component={Link}
                                  to={buildHref(
                                    `/products/${row.canonical_product_id}`,
                                  )}
                                  state={pulseReturnState}
                                  size="xs"
                                  fw={600}
                                  style={{ color: linkColor }}
                                >
                                  {decodeHtmlEntities(row.canonical_title)}
                                </Anchor>
                                <Text size="xs" c="dimmed" ff="monospace">
                                  {row.sku ?? `#${row.canonical_product_id}`}
                                </Text>
                              </Stack>
                            </Group>
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            {formatAnalyticalValue(
                              row.ga4_items_viewed,
                              "count",
                            )}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            {formatAnalyticalValue(
                              row.ga4_items_added_to_cart,
                              "count",
                            )}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            {formatAnalyticalValue(
                              row.ga4_items_purchased,
                              "count",
                            )}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            {ga4CurrencyMismatch
                              ? "⊘ Withheld"
                              : formatAnalyticalValue(
                                  row.ga4_item_revenue,
                                  "currency",
                                  ga4SummaryQuery.data?.currency_code ??
                                    catalogCurrency,
                                  true,
                                )}
                          </Table.Td>
                          <Table.Td ta="right">
                            <Group gap="xs" justify="flex-end" wrap="nowrap">
                              <Anchor
                                component={Link}
                                to={buildHref(
                                  `/products/${row.canonical_product_id}`,
                                )}
                                state={pulseReturnState}
                                size="xs"
                                fw={600}
                                style={{ color: linkColor }}
                              >
                                Inspect
                              </Anchor>
                              <Anchor
                                component={Link}
                                to={buildHref("/compare", {
                                  compareMode: "cohort",
                                  compareTarget: row.canonical_product_id,
                                })}
                                state={pulseReturnState}
                                size="xs"
                                style={{ color: linkColor }}
                              >
                                Cohort
                              </Anchor>
                            </Group>
                          </Table.Td>
                        </Table.Tr>
                      ))}
                  </Table.Tbody>
                </Table>
              </Box>
            )}

            {activeLens === "ads" && (
              <Box
                style={{ overflowX: "auto" }}
                tabIndex={0}
                role="region"
                aria-label="Top canonical products by Google Ads Shopping spend table"
              >
                <Table
                  miw={620}
                  striped
                  highlightOnHover
                  verticalSpacing="xs"
                  horizontalSpacing="sm"
                  aria-label="Top canonical products by Google Ads Shopping spend"
                >
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Product</Table.Th>
                      <Table.Th>Stock</Table.Th>
                      <Table.Th ta="right">
                        Spend (
                        {adsSummaryQuery.data?.currency_code ?? catalogCurrency}
                        )
                      </Table.Th>
                      <Table.Th ta="right">Clicks</Table.Th>
                      <Table.Th ta="right">
                        Conv. Value (
                        {adsSummaryQuery.data?.currency_code ?? catalogCurrency}
                        )
                      </Table.Th>
                      <Table.Th ta="right">ROAS</Table.Th>
                      <Table.Th ta="right">Next Action</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {(topAdsProductsQuery.data?.items ?? [])
                      .filter(
                        (row) =>
                          row.ads_cost !== null && row.ads_cost !== undefined,
                      )
                      .map((row) => (
                        <Table.Tr key={row.canonical_product_id}>
                          <Table.Td>
                            <Group gap="xs" wrap="nowrap" align="center">
                              <ProductThumbnail
                                src={row.primary_thumbnail_url}
                                size={32}
                                decorative
                                testId={`pulse-ads-thumb-${row.canonical_product_id}`}
                              />
                              <Stack gap={1}>
                                <Anchor
                                  component={Link}
                                  to={buildHref(
                                    `/products/${row.canonical_product_id}`,
                                  )}
                                  state={pulseReturnState}
                                  size="xs"
                                  fw={600}
                                  style={{ color: linkColor }}
                                >
                                  {decodeHtmlEntities(row.canonical_title)}
                                </Anchor>
                                <Text size="xs" c="dimmed" ff="monospace">
                                  {row.sku ?? `#${row.canonical_product_id}`}
                                </Text>
                              </Stack>
                            </Group>
                          </Table.Td>
                          <Table.Td>
                            <SemanticPill
                              tone={getStockStatusTone(row.stock_status)}
                            >
                              {formatStockStatusLabel(row.stock_status)}
                            </SemanticPill>
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            {formatAnalyticalValue(
                              row.ads_cost,
                              "currency",
                              adsSummaryQuery.data?.currency_code ??
                                catalogCurrency,
                              true,
                            )}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            {formatAnalyticalValue(row.ads_clicks, "count")}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            {formatAnalyticalValue(
                              row.ads_conversion_value,
                              "currency",
                              adsSummaryQuery.data?.currency_code ??
                                catalogCurrency,
                              true,
                            )}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            {row.ads_roas !== null && row.ads_roas !== undefined
                              ? formatAnalyticalValue(row.ads_roas, "roas")
                              : "—"}
                          </Table.Td>
                          <Table.Td ta="right">
                            <Group gap="xs" justify="flex-end" wrap="nowrap">
                              <Anchor
                                component={Link}
                                to={buildHref(
                                  `/products/${row.canonical_product_id}`,
                                )}
                                state={pulseReturnState}
                                size="xs"
                                fw={600}
                                style={{ color: linkColor }}
                              >
                                Inspect
                              </Anchor>
                              <Anchor
                                component={Link}
                                to={buildHref("/compare", {
                                  compareMode: "cohort",
                                  compareTarget: row.canonical_product_id,
                                })}
                                state={pulseReturnState}
                                size="xs"
                                style={{ color: linkColor }}
                              >
                                Cohort
                              </Anchor>
                            </Group>
                          </Table.Td>
                        </Table.Tr>
                      ))}
                  </Table.Tbody>
                </Table>
              </Box>
            )}
          </Stack>
        </Paper>
      )}
    </Stack>
  );
}
