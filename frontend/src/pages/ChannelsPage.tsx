import { Button, Group, Select, Stack, Tabs, Title } from "@mantine/core";
import { ArrowLeft } from "lucide-react";
import { useCallback, useEffect, useMemo } from "react";
import {
  Link,
  useLocation,
  useNavigate,
  useOutletContext,
  useParams,
} from "react-router";
import { formatPropertyOptionLabel } from "../api/intelligenceFormat";
import { AnalyticalState } from "../components/analytical/AnalyticalState";
import type { ChannelAvailabilityEntry } from "../components/analytical/ProvenanceDrawer";
import { SemanticPill } from "../components/analytical/SemanticPill";
import { AdsChannelPanel } from "../components/channels/AdsChannelPanel";
import { Ga4ChannelPanel } from "../components/channels/Ga4ChannelPanel";
import { GscChannelPanel } from "../components/channels/GscChannelPanel";
import type { PipShellOutletContext } from "../components/layout/PipAppShell";
import { resolveBoundProperty } from "../domain/capabilities";
import { translateApiError } from "../query/errorTranslation";
import {
  useAdsSummaryQuery,
  useGa4SummaryQuery,
  useGscSummaryQuery,
} from "../query/useChannelQueries";
import { type ChannelTab, parseChannelParam } from "../routing/urlState";

export function ChannelsPage() {
  const { channel: rawChannelParam } = useParams<{ channel?: string }>();
  const navigate = useNavigate();
  const location = useLocation();
  const { capabilities, activeContext, urlState, setPageProvenance } =
    useOutletContext<PipShellOutletContext>();

  const { state, updateUrlState, buildHref, returnOrigin } = urlState;
  const selectedStoreCode =
    capabilities.status === "ready"
      ? (capabilities.selectedSource?.code ?? null)
      : null;
  const storeName =
    capabilities.selectedSource?.name ?? selectedStoreCode ?? "Active Store";

  const requestedChannel = parseChannelParam(rawChannelParam);
  const firstAvailableChannel = useMemo<ChannelTab | null>(() => {
    if (capabilities.channels.hasGsc) return "gsc";
    if (capabilities.channels.hasGa4) return "ga4";
    if (capabilities.channels.hasAds) return "ads";
    return null;
  }, [
    capabilities.channels.hasGsc,
    capabilities.channels.hasGa4,
    capabilities.channels.hasAds,
  ]);

  const activeChannel: ChannelTab | null = useMemo(() => {
    if (!firstAvailableChannel) return null;
    if (requestedChannel === "gsc" && capabilities.channels.hasGsc) {
      return "gsc";
    }
    if (requestedChannel === "ga4" && capabilities.channels.hasGa4) {
      return "ga4";
    }
    if (requestedChannel === "ads" && capabilities.channels.hasAds) {
      return "ads";
    }
    return firstAvailableChannel;
  }, [
    requestedChannel,
    firstAvailableChannel,
    capabilities.channels.hasGsc,
    capabilities.channels.hasGa4,
    capabilities.channels.hasAds,
  ]);

  // Redirect bare /channels or an unconfigured channel param cleanly to the first configured channel
  useEffect(() => {
    if (capabilities.status !== "ready" || !activeChannel) return;
    if (requestedChannel !== activeChannel) {
      const targetHref = buildHref(`/channels/${activeChannel}`);
      void navigate(targetHref, { replace: true, state: location.state });
    }
  }, [
    capabilities.status,
    activeChannel,
    requestedChannel,
    buildHref,
    navigate,
    location.state,
  ]);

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

  const gscSummaryQuery = useGscSummaryQuery({
    propertyCode: boundGsc.active?.property_code ?? null,
    dateFrom: state.dateFrom,
    dateTo: state.dateTo,
    enabled:
      capabilities.status === "ready" &&
      activeChannel === "gsc" &&
      Boolean(boundGsc.active),
  });

  const ga4SummaryQuery = useGa4SummaryQuery({
    propertyCode: boundGa4.active?.property_code ?? null,
    dateFrom: state.dateFrom,
    dateTo: state.dateTo,
    enabled:
      capabilities.status === "ready" &&
      activeChannel === "ga4" &&
      Boolean(boundGa4.active),
  });

  const adsSummaryQuery = useAdsSummaryQuery({
    accountCode: boundAds.active?.property_code ?? null,
    dateFrom: state.dateFrom,
    dateTo: state.dateTo,
    enabled:
      capabilities.status === "ready" &&
      activeChannel === "ads" &&
      Boolean(boundAds.active),
  });

  // Infer active store catalog currency from preferred active GA4/Ads or fallback context
  const catalogCurrency = useMemo(() => {
    if (!selectedStoreCode || !activeContext) return null;
    const preferredGa4 = capabilities.channels.ga4.find((p) => p.is_preferred);
    if (preferredGa4?.currency_code) return preferredGa4.currency_code;
    const preferredAds = capabilities.channels.ads.find((a) => a.is_preferred);
    if (preferredAds?.currency_code) return preferredAds.currency_code;
    return null;
  }, [
    selectedStoreCode,
    activeContext,
    capabilities.channels.ga4,
    capabilities.channels.ads,
  ]);

  // Register channel provenance into the shared ProvenanceDrawer
  useEffect(() => {
    if (activeChannel === "gsc" && gscSummaryQuery.data) {
      const s = gscSummaryQuery.data;
      const avail: ChannelAvailabilityEntry[] = [
        {
          label: `Organic Search (GSC · ${s.property_code})`,
          availability: {
            state:
              s.total_observation_rows > 0
                ? "matched_available"
                : "no_observations_in_window",
            source_kind: "gsc",
            property_code: s.property_code,
            last_import_at: s.quality.last_import_at,
            last_import_status: s.quality.pagination_complete
              ? "succeeded"
              : "partial",
            latest_data_date: s.quality.latest_data_date,
            note: s.quality.completeness_note,
          },
        },
      ];
      setPageProvenance({
        scopeLabel: `Channels · GSC (${s.display_name})`,
        lastApiFetchAt: gscSummaryQuery.dataUpdatedAt || null,
        lastSourceIngestionAt:
          s.quality.last_import_at ??
          capabilities.selectedSource?.last_import_at ??
          null,
        channelAvailabilities: avail,
      });
      return;
    }

    if (activeChannel === "ga4" && ga4SummaryQuery.data) {
      const s = ga4SummaryQuery.data;
      const latestGa4Date = boundGa4.active?.max_observed_fact_date ?? null;
      const lastGa4ImportAt = boundGa4.active?.last_succeeded_import_at ?? null;
      const avail: ChannelAvailabilityEntry[] = [
        {
          label: `Behavioral (GA4 · ${s.property_code} · ${s.currency_code})`,
          availability: {
            state:
              s.total_fact_rows > 0
                ? "matched_available"
                : "no_observations_in_window",
            source_kind: "ga4",
            property_code: s.property_code,
            last_import_at: lastGa4ImportAt,
            last_import_status: lastGa4ImportAt ? "succeeded" : null,
            latest_data_date: latestGa4Date,
            note:
              s.lifecycle_status === "legacy"
                ? `Legacy GA4 property (${s.currency_code}) isolated from preferred active property. Event-based analytics; not WooCommerce order revenue.`
                : `Active GA4 property (${s.currency_code}, ${s.time_zone}). Event-based analytics; not WooCommerce order revenue.`,
          },
        },
      ];
      setPageProvenance({
        scopeLabel: `Channels · GA4 (${s.display_name})`,
        lastApiFetchAt: ga4SummaryQuery.dataUpdatedAt || null,
        lastSourceIngestionAt:
          lastGa4ImportAt ??
          capabilities.selectedSource?.last_import_at ??
          null,
        channelAvailabilities: avail,
      });
      return;
    }

    if (activeChannel === "ads" && adsSummaryQuery.data) {
      const s = adsSummaryQuery.data;
      const lastAdsImportAt = boundAds.active?.last_succeeded_import_at ?? null;
      const avail: ChannelAvailabilityEntry[] = [
        {
          label: `Paid Ads (${s.account_code} · ${s.currency_code})`,
          availability: {
            state:
              s.campaign_rows > 0 || s.product_rows > 0
                ? "matched_available"
                : "no_observations_in_window",
            source_kind: "google_ads",
            property_code: s.account_code,
            last_import_at: lastAdsImportAt,
            last_import_status: lastAdsImportAt ? "succeeded" : null,
            latest_data_date:
              s.available_product_date_max ??
              s.available_campaign_date_max ??
              boundAds.active?.max_observed_fact_date ??
              null,
            note: `Campaign spend ${s.campaign_cost_eur} ${s.currency_code} vs Shopping spend ${s.product_cost_eur} ${s.currency_code}. ${s.limitations[0] ?? ""}`.trim(),
          },
        },
      ];
      setPageProvenance({
        scopeLabel: `Channels · Google Ads (${s.display_name})`,
        lastApiFetchAt: adsSummaryQuery.dataUpdatedAt || null,
        lastSourceIngestionAt:
          lastAdsImportAt ??
          capabilities.selectedSource?.last_import_at ??
          null,
        channelAvailabilities: avail,
      });
      return;
    }

    setPageProvenance(null);
  }, [
    activeChannel,
    boundGa4.active?.max_observed_fact_date,
    boundGa4.active?.last_succeeded_import_at,
    boundAds.active?.max_observed_fact_date,
    boundAds.active?.last_succeeded_import_at,
    gscSummaryQuery.data,
    gscSummaryQuery.dataUpdatedAt,
    ga4SummaryQuery.data,
    ga4SummaryQuery.dataUpdatedAt,
    adsSummaryQuery.data,
    adsSummaryQuery.dataUpdatedAt,
    capabilities.selectedSource?.last_import_at,
    setPageProvenance,
  ]);

  const currentChannelHref = `${location.pathname}${location.search}`;
  const buildDetailHref = useCallback(
    (canonicalId: number) => buildHref(`/products/${canonicalId}`),
    [buildHref],
  );
  const buildProductsSearchHref = useCallback(
    (q: string) =>
      buildHref("/products", {
        q,
        page: 1,
        channelView: "products",
        matchStatus: null,
        channelSort: null,
      }),
    [buildHref],
  );
  const buildCohortHref = useCallback(
    (canonicalId: number) =>
      buildHref("/compare", {
        compareMode: "cohort",
        compareTarget: canonicalId,
      }),
    [buildHref],
  );

  const handleSwitchChannel = (nextTab: string | null) => {
    if (nextTab !== "gsc" && nextTab !== "ga4" && nextTab !== "ads") return;
    const href = buildHref(`/channels/${nextTab}`, {
      channelView: "products",
      matchStatus: null,
      channelSort: null,
      feedLang: null,
      feedLabel: null,
      q: "",
      page: 1,
    });
    void navigate(href, { state: location.state });
  };

  if (capabilities.status === "loading") {
    return (
      <AnalyticalState
        kind="loading"
        title="Loading authorized channel capabilities…"
        description="Resolving configured GSC properties, GA4 properties, and Google Ads accounts for the active store."
      />
    );
  }

  if (capabilities.status === "no_sources" || !selectedStoreCode) {
    return (
      <AnalyticalState
        kind="empty"
        title="No authorized catalog stores available"
        description="Channel investigation requires an authorized store context."
      />
    );
  }

  if (capabilities.mode === "catalog_only" || !activeChannel) {
    return (
      <Stack gap="md">
        <Group justify="space-between" align="center">
          <Title order={2} size="h3">
            Channels
          </Title>
          <SemanticPill tone="neutral">{storeName}</SemanticPill>
        </Group>
        <AnalyticalState
          kind="empty"
          title="No telemetry channels configured for this store"
          description={`${storeName} currently operates in Commercial Catalog Mode (no GSC properties, GA4 properties, or Google Ads accounts bound). Switch to a telemetry-enabled store or return to Products.`}
        />
        <Group>
          <Button
            component={Link}
            to={buildHref("/products")}
            size="xs"
            variant="default"
          >
            Return to Products
          </Button>
        </Group>
      </Stack>
    );
  }

  const backHref = returnOrigin.returnTo;
  const backLabel = returnOrigin.returnLabel ?? "Products";

  return (
    <Stack gap="sm">
      {/* Compact Header, Optional Return Trail, Channel Tabs & Property/Account Selector */}
      <Group justify="space-between" align="center" wrap="wrap" gap="xs">
        <Group gap="xs" align="center" wrap="wrap">
          {backHref && (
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
          )}
          <Title order={2} size="h3">
            Channel Investigation
          </Title>
          <SemanticPill tone="accent">{storeName}</SemanticPill>
        </Group>

        <Group gap="xs" wrap="wrap" align="center">
          {activeChannel === "gsc" && capabilities.channels.gsc.length > 0 && (
            <Select
              aria-label="GSC property"
              size="xs"
              w={240}
              value={boundGsc.active?.property_code ?? null}
              onChange={(val) =>
                updateUrlState({ gscProperty: val ?? null, page: 1 })
              }
              data={capabilities.channels.gsc.map((p) => ({
                value: p.property_code,
                label: p.display_name,
              }))}
            />
          )}

          {activeChannel === "ga4" && capabilities.channels.ga4.length > 0 && (
            <Select
              aria-label="GA4 property"
              size="xs"
              w={260}
              value={boundGa4.active?.property_code ?? null}
              onChange={(val) =>
                updateUrlState({ ga4Property: val ?? null, page: 1 })
              }
              data={capabilities.channels.ga4.map((p) => ({
                value: p.property_code,
                label: formatPropertyOptionLabel(p),
              }))}
            />
          )}

          {activeChannel === "ads" && capabilities.channels.ads.length > 0 && (
            <Select
              aria-label="Google Ads account"
              size="xs"
              w={240}
              value={boundAds.active?.property_code ?? null}
              onChange={(val) =>
                updateUrlState({ adsAccount: val ?? null, page: 1 })
              }
              data={capabilities.channels.ads.map((a) => {
                const currencyCode = a.currency_code;
                const alreadyIncludesCurrency =
                  currencyCode != null &&
                  a.display_name
                    .toUpperCase()
                    .includes(currencyCode.toUpperCase());
                return {
                  value: a.property_code,
                  label:
                    currencyCode && !alreadyIncludesCurrency
                      ? `${a.display_name} (${currencyCode})`
                      : a.display_name,
                };
              })}
            />
          )}
        </Group>
      </Group>

      {/* Channel Switcher Tabs (Capability-Gated) */}
      <Tabs
        value={activeChannel}
        onChange={handleSwitchChannel}
        keepMounted={false}
      >
        <Tabs.List>
          <Tabs.Tab value="gsc" disabled={!capabilities.channels.hasGsc}>
            Organic Search (GSC)
          </Tabs.Tab>
          <Tabs.Tab value="ga4" disabled={!capabilities.channels.hasGa4}>
            Behavioral (GA4)
          </Tabs.Tab>
          <Tabs.Tab value="ads" disabled={!capabilities.channels.hasAds}>
            Paid Ads (Google Ads)
          </Tabs.Tab>
        </Tabs.List>

        <Tabs.Panel value="gsc" pt="sm">
          {activeChannel === "gsc" && boundGsc.active && (
            <GscChannelPanel
              propertyCode={boundGsc.active.property_code}
              dateFrom={state.dateFrom}
              dateTo={state.dateTo}
              summary={gscSummaryQuery.data}
              summaryLoading={gscSummaryQuery.isPending}
              summaryError={
                gscSummaryQuery.isError
                  ? translateApiError(gscSummaryQuery.error)
                  : null
              }
              onRetrySummary={() => void gscSummaryQuery.refetch()}
              view={state.channelView}
              matchFilter={state.matchStatus}
              searchQuery={state.q}
              sortField={state.channelSort}
              sortDir={state.sortDir}
              page={state.page}
              pageSize={state.pageSize}
              returnTo={currentChannelHref}
              buildDetailHref={buildDetailHref}
              buildProductsSearchHref={buildProductsSearchHref}
              buildCohortHref={buildCohortHref}
              onUpdateState={updateUrlState}
            />
          )}
        </Tabs.Panel>

        <Tabs.Panel value="ga4" pt="sm">
          {activeChannel === "ga4" && boundGa4.active && (
            <Ga4ChannelPanel
              propertyCode={boundGa4.active.property_code}
              catalogCurrency={catalogCurrency}
              dateFrom={state.dateFrom}
              dateTo={state.dateTo}
              summary={ga4SummaryQuery.data}
              summaryLoading={ga4SummaryQuery.isPending}
              summaryError={
                ga4SummaryQuery.isError
                  ? translateApiError(ga4SummaryQuery.error)
                  : null
              }
              onRetrySummary={() => void ga4SummaryQuery.refetch()}
              view={state.channelView}
              matchFilter={state.matchStatus}
              searchQuery={state.q}
              sortField={state.channelSort}
              sortDir={state.sortDir}
              page={state.page}
              pageSize={state.pageSize}
              returnTo={currentChannelHref}
              buildDetailHref={buildDetailHref}
              buildProductsSearchHref={buildProductsSearchHref}
              buildCohortHref={buildCohortHref}
              onUpdateState={updateUrlState}
            />
          )}
        </Tabs.Panel>

        <Tabs.Panel value="ads" pt="sm">
          {activeChannel === "ads" && boundAds.active && (
            <AdsChannelPanel
              accountCode={boundAds.active.property_code}
              catalogCurrency={catalogCurrency}
              dateFrom={state.dateFrom}
              dateTo={state.dateTo}
              summary={adsSummaryQuery.data}
              summaryLoading={adsSummaryQuery.isPending}
              summaryError={
                adsSummaryQuery.isError
                  ? translateApiError(adsSummaryQuery.error)
                  : null
              }
              onRetrySummary={() => void adsSummaryQuery.refetch()}
              view={state.channelView}
              matchFilter={state.matchStatus}
              feedLang={state.feedLang}
              feedLabel={state.feedLabel}
              searchQuery={state.q}
              sortField={state.channelSort}
              sortDir={state.sortDir}
              page={state.page}
              pageSize={state.pageSize}
              returnTo={currentChannelHref}
              buildDetailHref={buildDetailHref}
              buildProductsSearchHref={buildProductsSearchHref}
              buildCohortHref={buildCohortHref}
              onUpdateState={updateUrlState}
            />
          )}
        </Tabs.Panel>
      </Tabs>
    </Stack>
  );
}
