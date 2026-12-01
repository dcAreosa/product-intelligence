import {
  Alert,
  AppShell,
  Badge,
  Burger,
  Button,
  Divider,
  Group,
  NavLink,
  Paper,
  Select,
  Stack,
  Text,
  Title,
  Tooltip,
  useComputedColorScheme,
  useMantineColorScheme,
} from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import {
  Activity,
  Database,
  GitCompareArrows,
  Info,
  Moon,
  Package,
  RefreshCw,
  Sparkles,
  Sun,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, Outlet, useLocation } from "react-router";
import type { IntelligenceContext } from "../../api/intelligence";
import {
  type StoreCapabilities,
  deriveStoreCapabilities,
} from "../../domain/capabilities";
import {
  type TranslatedApiError,
  translateApiError,
} from "../../query/errorTranslation";
import {
  useExplicitApiRefresh,
  useHealthQueries,
  useIntelligenceContextQuery,
} from "../../query/useFoundationQueries";
import type { UrlRecoveryIssue } from "../../routing/urlState";
import { useAnalyticalUrlState } from "../../routing/useAnalyticalUrlState";
import {
  getSemanticToneColors,
  writeStoredColorScheme,
} from "../../theme/pipTheme";
import { AnalyticalState } from "../analytical/AnalyticalState";
import type { MetricProvenancePayload } from "../analytical/MetricValue";
import {
  type FreshnessSummary,
  ProvenanceDrawer,
} from "../analytical/ProvenanceDrawer";
import { SemanticPill } from "../analytical/SemanticPill";
import { ErrorBoundary } from "./ErrorBoundary";
import { ReportingWindowControl } from "./ReportingWindowControl";

export interface PipShellOutletContext {
  capabilities: StoreCapabilities;
  activeContext: IntelligenceContext | undefined;
  contextError: TranslatedApiError | null;
  urlState: ReturnType<typeof useAnalyticalUrlState>;
  freshness: FreshnessSummary;
  openProvenance: (metric?: MetricProvenancePayload) => void;
  setPageProvenance: (override: Partial<FreshnessSummary> | null) => void;
  refreshApi: () => Promise<void>;
  isRefreshing: boolean;
}

interface LatchedRecoveryNotice {
  key: string;
  issues: UrlRecoveryIssue[];
}

interface LatchedStoreNotice {
  key: string;
  message: string;
}

export function PipAppShell() {
  const [navOpened, { toggle: toggleNav, close: closeNav }] =
    useDisclosure(false);
  const [drawerOpened, { open: openDrawer, close: closeDrawer }] =
    useDisclosure(false);
  const [focusedMetric, setFocusedMetric] =
    useState<MetricProvenancePayload | null>(null);
  const [pageProvenance, setPageProvenanceState] =
    useState<Partial<FreshnessSummary> | null>(null);
  const [recoveryNotice, setRecoveryNotice] =
    useState<LatchedRecoveryNotice | null>(null);
  const [dismissedRecoveryKey, setDismissedRecoveryKey] = useState<string>("");
  const [storeNotice, setStoreNotice] = useState<LatchedStoreNotice | null>(
    null,
  );
  const [dismissedStoreNoticeKey, setDismissedStoreNoticeKey] =
    useState<string>("");

  const location = useLocation();
  const urlState = useAnalyticalUrlState();
  const { setColorScheme } = useMantineColorScheme();
  const computedScheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = computedScheme === "dark";
  const mutedFg = dark ? "#cbd5e1" : "#475569";

  // F01: Always fetch unscoped authorized context first so unauthorized ?store=...
  // cannot trigger a premature 403 before authorized_sources are known.
  const baseContextQuery = useIntelligenceContextQuery(null);
  const health = useHealthQueries();
  const refreshApi = useExplicitApiRefresh();
  const [isRefreshing, setIsRefreshing] = useState(false);

  const baseContextError = useMemo(
    () =>
      baseContextQuery.isError
        ? translateApiError(baseContextQuery.error)
        : null,
    [baseContextQuery.isError, baseContextQuery.error],
  );

  const capabilities = useMemo(
    () =>
      deriveStoreCapabilities({
        context: baseContextQuery.data,
        requestedSourceCode: urlState.state.store,
        isLoading: baseContextQuery.isPending,
        errorKind: baseContextError
          ? baseContextError.kind === "unauthorized" ||
            baseContextError.kind === "forbidden"
            ? baseContextError.kind
            : "other"
          : null,
      }),
    [
      baseContextQuery.data,
      baseContextQuery.isPending,
      urlState.state.store,
      baseContextError,
    ],
  );

  // Secondary store-scoped query runs whenever multiple authorized sources exist so
  // store-scoped categories never mix across stores (unscoped context aggregates
  // categories across all sources, including sources[0]).
  const authorizedStoreCode =
    capabilities.status === "ready" ? capabilities.selectedSource?.code : null;
  const needsScopedContext = Boolean(
    authorizedStoreCode && (baseContextQuery.data?.sources.length ?? 0) > 1,
  );
  const scopedContextQuery = useIntelligenceContextQuery(authorizedStoreCode, {
    enabled: needsScopedContext,
  });

  const activeContextQuery = needsScopedContext
    ? scopedContextQuery
    : baseContextQuery;
  const contextError =
    baseContextError ??
    (needsScopedContext && scopedContextQuery.isError
      ? translateApiError(scopedContextQuery.error)
      : null);

  // F01: Coherent single-pass URL canonicalization & store reconciliation.
  // Latches dismissible notices BEFORE replacing malformed URL parameters so notices
  // persist across canonicalization without causing duplicate history entries or loops.
  useEffect(() => {
    if (urlState.hadInvalidParams) {
      const nextKey = `${location.pathname}|${urlState.issues
        .map((i) => `${i.param}:${i.rawValue}`)
        .join("|")}`;
      if (nextKey !== dismissedRecoveryKey) {
        setRecoveryNotice((prev) =>
          prev?.key === nextKey
            ? prev
            : { key: nextKey, issues: urlState.issues },
        );
      }
    }

    const reconciledReason = capabilities.reconciledStoreReason;
    if (
      capabilities.status === "ready" &&
      capabilities.reconciledStoreFrom &&
      reconciledReason
    ) {
      const storeKey = `${capabilities.reconciledStoreFrom}->${capabilities.selectedSource?.code ?? ""}`;
      if (storeKey !== dismissedStoreNoticeKey) {
        setStoreNotice((prev) =>
          prev?.key === storeKey
            ? prev
            : { key: storeKey, message: reconciledReason },
        );
      }
    }

    const storeNeedsUpdate =
      capabilities.status === "ready" &&
      capabilities.selectedSource !== null &&
      urlState.state.store !== capabilities.selectedSource.code;

    if (urlState.hadInvalidParams || storeNeedsUpdate) {
      urlState.updateUrlState(
        storeNeedsUpdate && capabilities.selectedSource
          ? { store: capabilities.selectedSource.code }
          : {},
        { replace: true },
      );
    }
  }, [
    location.pathname,
    urlState,
    capabilities.status,
    capabilities.selectedSource,
    capabilities.reconciledStoreFrom,
    capabilities.reconciledStoreReason,
    dismissedRecoveryKey,
    dismissedStoreNoticeKey,
  ]);

  const handleToggleColorScheme = () => {
    const next = dark ? "light" : "dark";
    setColorScheme(next);
    writeStoredColorScheme(next);
  };

  const handleRefreshFromApi = async () => {
    setIsRefreshing(true);
    try {
      await refreshApi();
    } finally {
      setIsRefreshing(false);
    }
  };

  const openProvenance = useCallback(
    (metric?: MetricProvenancePayload) => {
      setFocusedMetric(metric ?? null);
      openDrawer();
    },
    [openDrawer],
  );

  const setPageProvenance = useCallback(
    (override: Partial<FreshnessSummary> | null) => {
      setPageProvenanceState(override);
    },
    [],
  );

  // Clear route-scoped provenance overrides whenever the active route path changes
  useEffect(() => {
    setPageProvenanceState(null);
  }, [location.pathname]);

  const activeContext = needsScopedContext
    ? scopedContextQuery.data
    : baseContextQuery.data;

  const baseFreshness: FreshnessSummary = useMemo(
    () => ({
      cacheState: activeContextQuery.isFetching
        ? "fetching"
        : activeContextQuery.data
          ? activeContextQuery.isStale
            ? "stale"
            : "fresh"
          : "unavailable",
      lastApiFetchAt:
        activeContextQuery.dataUpdatedAt ||
        baseContextQuery.dataUpdatedAt ||
        null,
      lastSourceIngestionAt:
        capabilities.selectedSource?.last_import_at ?? null,
      requestedDateFrom: urlState.state.dateFrom,
      requestedDateTo: urlState.state.dateTo,
      windowCoverage: null,
      scopeLabel: "Store Context",
    }),
    [
      activeContextQuery.isFetching,
      activeContextQuery.data,
      activeContextQuery.isStale,
      activeContextQuery.dataUpdatedAt,
      baseContextQuery.dataUpdatedAt,
      capabilities.selectedSource?.last_import_at,
      urlState.state.dateFrom,
      urlState.state.dateTo,
    ],
  );

  const freshness: FreshnessSummary = useMemo(
    () => ({
      ...baseFreshness,
      ...pageProvenance,
      lastSourceIngestionAt:
        pageProvenance?.lastSourceIngestionAt ??
        baseFreshness.lastSourceIngestionAt,
      lastApiFetchAt:
        pageProvenance?.lastApiFetchAt ?? baseFreshness.lastApiFetchAt,
    }),
    [baseFreshness, pageProvenance],
  );

  const isProductsActive =
    location.pathname === "/products" ||
    location.pathname.startsWith("/products/");
  const isCompareActive = location.pathname.startsWith("/compare");
  const isChannelsActive = location.pathname.startsWith("/channels");
  const isOverviewActive = location.pathname.startsWith("/overview");
  const isStewardshipActive = location.pathname.startsWith("/stewardship");

  const telemetryDisabled =
    capabilities.status === "ready" && !capabilities.channels.hasAnyTelemetry;

  const disabledNavStyles = {
    root: {
      opacity: 1,
      cursor: "not-allowed",
      backgroundColor: dark ? "#1a1b1e" : "#f8fafc",
    },
    label: { color: mutedFg },
    description: { color: mutedFg },
  };

  const isApiReady =
    health.liveness.data?.status === "ok" &&
    health.readiness.data?.status === "ok" &&
    health.readiness.data?.database === "ok";

  const showRecoveryNotice =
    recoveryNotice !== null && recoveryNotice.key !== dismissedRecoveryKey;
  const showStoreNotice =
    storeNotice !== null && storeNotice.key !== dismissedStoreNoticeKey;

  const warnColors = getSemanticToneColors("warn", dark);
  const routeResetKey = `${location.pathname}${location.search}`;

  const outletContext: PipShellOutletContext = {
    capabilities,
    activeContext,
    contextError,
    urlState,
    freshness,
    openProvenance,
    setPageProvenance,
    refreshApi: handleRefreshFromApi,
    isRefreshing,
  };

  return (
    <>
      <AppShell
        header={{ height: { base: 104, sm: 62 } }}
        navbar={{
          width: 248,
          breakpoint: "md",
          collapsed: { mobile: !navOpened },
        }}
        padding="md"
      >
        <AppShell.Header px="md" py={8}>
          <Group justify="space-between" gap={8} wrap="wrap">
            <Group gap="xs" wrap="nowrap">
              <Burger
                opened={navOpened}
                onClick={toggleNav}
                hiddenFrom="md"
                size="sm"
                aria-label="Toggle primary navigation"
              />
              <Badge size="lg" variant="filled" color="indigo" radius="sm">
                PIP
              </Badge>
              <div>
                <Title order={1} size="sm" lh={1.15}>
                  Product Intelligence Platform
                </Title>
                <Text size="xs" c="dimmed" visibleFrom="sm">
                  Read-Only Multi-Source Analytical Workspace
                </Text>
              </div>
            </Group>

            <Group gap={6} wrap="nowrap">
              {capabilities.status === "ready" &&
                capabilities.authorizedSources.length > 0 && (
                  <Select
                    aria-label="Active store"
                    size="xs"
                    w={{ base: 155, sm: 240 }}
                    value={capabilities.selectedSource?.code ?? null}
                    onChange={(nextStore) => {
                      if (!nextStore) return;
                      urlState.updateUrlState({ store: nextStore });
                    }}
                    data={capabilities.authorizedSources.map((s) => ({
                      value: s.code,
                      label: `${s.name} (${s.product_count})`,
                    }))}
                  />
                )}
              <Tooltip label="Re-queries stored PIP API data; does not trigger external WooCommerce, GSC, GA4, or Ads imports">
                <Button
                  size="xs"
                  variant="default"
                  leftSection={<RefreshCw size={14} />}
                  loading={isRefreshing || activeContextQuery.isFetching}
                  onClick={() => void handleRefreshFromApi()}
                  aria-label="Refresh from API"
                >
                  <Text span size="xs" visibleFrom="sm">
                    Refresh from API
                  </Text>
                  <Text span size="xs" hiddenFrom="sm">
                    Refresh
                  </Text>
                </Button>
              </Tooltip>
              <Button
                size="xs"
                variant="default"
                leftSection={<Info size={14} />}
                onClick={() => openProvenance()}
                aria-label="Provenance"
              >
                <Text span size="xs" visibleFrom="sm">
                  Provenance
                </Text>
              </Button>
              <Button
                size="xs"
                variant="default"
                aria-label={
                  dark
                    ? "Switch to light color scheme"
                    : "Switch to dark color scheme"
                }
                onClick={handleToggleColorScheme}
              >
                {dark ? <Sun size={14} /> : <Moon size={14} />}
              </Button>
            </Group>
          </Group>
        </AppShell.Header>

        <AppShell.Navbar p="sm" aria-label="Primary workspace navigation">
          <Stack justify="space-between" h="100%" gap="sm">
            <Stack gap={4}>
              {/* F05: Real React Router Links for enabled destinations; non-navigable disabled buttons when capability-gated */}
              <NavLink
                component={Link}
                to={urlState.buildHref("/products")}
                label="Products"
                description={
                  telemetryDisabled
                    ? "Commercial catalog mode"
                    : "Discovery & Detail"
                }
                leftSection={<Package size={16} />}
                rightSection={
                  capabilities.selectedSource ? (
                    <SemanticPill tone="neutral">
                      {capabilities.selectedSource.product_count}
                    </SemanticPill>
                  ) : null
                }
                active={isProductsActive}
                aria-current={isProductsActive ? "page" : undefined}
                onClick={closeNav}
              />
              <NavLink
                component={Link}
                to={urlState.buildHref("/compare", {
                  compareMode: urlState.state.compareMode,
                  compareIds: urlState.state.compareIds,
                  compareTarget: urlState.state.compareTarget,
                })}
                label="Compare & Cohort"
                description="Products · Periods · Cohort"
                pl="lg"
                leftSection={<GitCompareArrows size={15} />}
                rightSection={
                  urlState.state.compareIds.length > 0 ? (
                    <SemanticPill tone="accent">
                      {urlState.state.compareIds.length}
                    </SemanticPill>
                  ) : null
                }
                active={isCompareActive}
                aria-current={isCompareActive ? "page" : undefined}
                onClick={closeNav}
              />
              {telemetryDisabled ? (
                <NavLink
                  component="button"
                  type="button"
                  label="Channels"
                  description="Unavailable (catalog-only)"
                  leftSection={<Sparkles size={16} />}
                  disabled
                  aria-disabled="true"
                  styles={disabledNavStyles}
                  active={false}
                />
              ) : (
                <NavLink
                  component={Link}
                  to={urlState.buildHref(
                    `/channels/${capabilities.channels.hasGsc ? "gsc" : capabilities.channels.hasGa4 ? "ga4" : "ads"}`,
                  )}
                  label="Channels"
                  description="GSC · GA4 · Paid Ads"
                  leftSection={<Sparkles size={16} />}
                  active={isChannelsActive}
                  aria-current={isChannelsActive ? "page" : undefined}
                  onClick={closeNav}
                />
              )}
              {telemetryDisabled ? (
                <NavLink
                  component="button"
                  type="button"
                  label="Store Pulse"
                  description="Unavailable (catalog-only)"
                  leftSection={<Activity size={16} />}
                  disabled
                  aria-disabled="true"
                  styles={disabledNavStyles}
                  active={false}
                />
              ) : (
                <NavLink
                  component={Link}
                  to={urlState.buildHref("/overview")}
                  label="Store Pulse"
                  description="Signals & Launchpad"
                  leftSection={<Activity size={16} />}
                  active={isOverviewActive}
                  aria-current={isOverviewActive ? "page" : undefined}
                  onClick={closeNav}
                />
              )}
              <NavLink
                component={Link}
                to={urlState.buildHref("/stewardship")}
                label="Data Stewardship"
                description="Ingestion & Reconciliation"
                leftSection={<Database size={16} />}
                active={isStewardshipActive}
                aria-current={isStewardshipActive ? "page" : undefined}
                onClick={closeNav}
              />
            </Stack>

            <Stack gap="xs">
              <Divider />
              <Paper withBorder p="xs">
                <Stack gap={4}>
                  <Group justify="space-between" gap="xs">
                    <Text size="xs" fw={600}>
                      API &amp; DB Status
                    </Text>
                    {health.liveness.isPending || health.readiness.isPending ? (
                      <SemanticPill tone="neutral">Checking…</SemanticPill>
                    ) : health.liveness.isError || health.readiness.isError ? (
                      <SemanticPill tone="danger">Unreachable</SemanticPill>
                    ) : (
                      <SemanticPill tone={isApiReady ? "ok" : "warn"}>
                        {isApiReady ? "Ready" : "Degraded"}
                      </SemanticPill>
                    )}
                  </Group>
                  <Text size="xs" c="dimmed">
                    Read-only analytical API
                  </Text>
                </Stack>
              </Paper>
            </Stack>
          </Stack>
        </AppShell.Navbar>

        <AppShell.Main>
          <Stack gap="md" maw={1560} mx="auto">
            {/* Global Analytical Context Strip */}
            <Paper withBorder px="sm" py="xs">
              <Group justify="space-between" gap="sm" wrap="wrap">
                <ReportingWindowControl
                  dateFrom={urlState.state.dateFrom}
                  dateTo={urlState.state.dateTo}
                  maxDays={urlState.maxWindowDays}
                  onChangeWindow={(dateFrom, dateTo) =>
                    urlState.updateUrlState({ dateFrom, dateTo })
                  }
                />
                <Group gap="xs" wrap="wrap">
                  {capabilities.status === "ready" &&
                    capabilities.mode === "catalog_only" && (
                      <SemanticPill tone="neutral">
                        Commercial Catalog Mode (No Telemetry Configured)
                      </SemanticPill>
                    )}
                  {capabilities.status === "ready" &&
                    capabilities.mode === "multi_channel" && (
                      <SemanticPill tone="accent">
                        {[
                          capabilities.channels.hasGsc ? "GSC" : null,
                          capabilities.channels.hasGa4 ? "GA4" : null,
                          capabilities.channels.hasAds ? "Ads" : null,
                        ]
                          .filter(Boolean)
                          .join(" · ")}{" "}
                        Enabled
                      </SemanticPill>
                    )}
                  <Button
                    size="compact-xs"
                    variant="subtle"
                    onClick={() => openProvenance()}
                  >
                    Freshness &amp; grain rules
                  </Button>
                </Group>
              </Group>
            </Paper>

            {showRecoveryNotice && recoveryNotice && (
              <Alert
                role="status"
                withCloseButton
                closeButtonLabel="Dismiss URL recovery notice"
                onClose={() => {
                  setDismissedRecoveryKey(recoveryNotice.key);
                  setRecoveryNotice(null);
                }}
                title="URL parameters recovered safely"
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
                  {recoveryNotice.issues.map((issue) => (
                    <Text
                      key={`${issue.param}-${issue.rawValue}`}
                      size="xs"
                      style={{ color: warnColors.fg }}
                    >
                      • <strong>{issue.param}</strong>: {issue.message}
                    </Text>
                  ))}
                </Stack>
              </Alert>
            )}

            {showStoreNotice && storeNotice && (
              <Alert
                role="status"
                withCloseButton
                closeButtonLabel="Dismiss store reconciliation notice"
                onClose={() => {
                  setDismissedStoreNoticeKey(storeNotice.key);
                  setStoreNotice(null);
                }}
                title="Store context reconciled"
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
                  {storeNotice.message}
                </Text>
              </Alert>
            )}

            {/* F04: Route-keyed ErrorBoundary resets cleanly when navigating away from a throwing view */}
            <ErrorBoundary resetKey={routeResetKey}>
              {capabilities.status === "unauthorized" ? (
                <AnalyticalState
                  kind="unauthorized"
                  title="Authorization required for store context"
                  error={contextError}
                />
              ) : capabilities.status === "error" ? (
                <AnalyticalState
                  kind="error"
                  title="Unable to load analytical store context"
                  error={contextError}
                  actionLabel="Retry API request"
                  onAction={() => void handleRefreshFromApi()}
                />
              ) : (
                <Outlet context={outletContext} />
              )}
            </ErrorBoundary>
          </Stack>
        </AppShell.Main>
      </AppShell>

      <ProvenanceDrawer
        opened={drawerOpened}
        onClose={closeDrawer}
        focusedMetric={focusedMetric}
        capabilities={capabilities}
        freshness={freshness}
        stewardshipHref={urlState.buildHref("/stewardship")}
        stewardshipReturnTo={`${location.pathname}${location.search}`}
      />
    </>
  );
}
