import {
  Alert,
  Anchor,
  Box,
  Button,
  Group,
  Modal,
  Paper,
  Select,
  Stack,
  Text,
  Title,
  Tooltip,
  UnstyledButton,
  useComputedColorScheme,
} from "@mantine/core";
import {
  ArrowLeft,
  BarChart3,
  CalendarRange,
  ExternalLink,
  GitCompareArrows,
  ImageOff,
  Info,
  ShieldAlert,
  Sparkles,
  ZoomIn,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useOutletContext, useParams } from "react-router";
import type { SourceProductMember } from "../api/intelligence";
import { formatPropertyOptionLabel } from "../api/intelligenceFormat";
import { AnalyticalState } from "../components/analytical/AnalyticalState";
import type { ChannelAvailabilityEntry } from "../components/analytical/ProvenanceDrawer";
import { SemanticPill } from "../components/analytical/SemanticPill";
import type { PipShellOutletContext } from "../components/layout/PipAppShell";
import { ProductDetailKpiGrid } from "../components/products/ProductDetailKpiGrid";
import { ProductEvidenceTabs } from "../components/products/ProductEvidenceTabs";
import { ProductThumbnail } from "../components/products/ProductThumbnail";
import {
  decodeHtmlEntities,
  formatIngestionTimestamp,
  formatProductStatusLabel,
  formatStockStatusLabel,
  getStockStatusTone,
} from "../domain/analyticalFormat";
import { resolveBoundProperty } from "../domain/capabilities";
import { translateApiError } from "../query/errorTranslation";
import {
  useUnifiedProductDetailQuery,
  useUnifiedProductPerformanceQuery,
} from "../query/useProductQueries";
import { parsePositiveIdParam } from "../routing/urlState";
import { getSemanticToneColors } from "../theme/pipTheme";

interface MemberReconciliationNotice {
  key: string;
  message: string;
  crossStoreMember?: SourceProductMember;
}

export function ProductDetailPage() {
  const { capabilities, urlState, openProvenance, setPageProvenance } =
    useOutletContext<PipShellOutletContext>();
  const params = useParams();
  const location = useLocation();
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";
  const warnColors = getSemanticToneColors("warn", dark);
  const linkColor = dark ? "#93c5fd" : "#1d4ed8";

  const canonicalId = parsePositiveIdParam(params.canonicalId);
  const selectedStoreCode =
    capabilities.status === "ready"
      ? (capabilities.selectedSource?.code ?? null)
      : null;

  const { state, updateUrlState, buildHref, returnOrigin } = urlState;
  const [memberNotice, setMemberNotice] =
    useState<MemberReconciliationNotice | null>(null);
  const [imageModalOpen, setImageModalOpen] = useState(false);
  const [modalFailedSrc, setModalFailedSrc] = useState<string | null>(null);
  const lastReconciledMemberKeyRef = useRef<string>("");

  const boundGa4 = useMemo(
    () => resolveBoundProperty(capabilities.channels.ga4, state.ga4Property),
    [capabilities.channels.ga4, state.ga4Property],
  );
  const boundAds = useMemo(
    () => resolveBoundProperty(capabilities.channels.ads, state.adsAccount),
    [capabilities.channels.ads, state.adsAccount],
  );

  const detailQuery = useUnifiedProductDetailQuery({
    canonicalProductId: canonicalId,
    sourceCode: selectedStoreCode,
    enabled:
      capabilities.status === "ready" &&
      canonicalId !== null &&
      Boolean(selectedStoreCode),
  });

  // F03: Partition confirmed_members strictly by active store so cross-store listings
  // are never passed as source_product_id to the active store's performance query.
  const sameStoreMembers = useMemo(() => {
    if (!detailQuery.data || !selectedStoreCode) return [];
    return detailQuery.data.confirmed_members.filter(
      (m) => m.source_code === selectedStoreCode,
    );
  }, [detailQuery.data, selectedStoreCode]);

  const otherStoreMembers = useMemo(() => {
    if (!detailQuery.data || !selectedStoreCode) return [];
    return detailQuery.data.confirmed_members.filter(
      (m) => m.source_code !== selectedStoreCode,
    );
  }, [detailQuery.data, selectedStoreCode]);

  const matchedSameStoreMember = useMemo(() => {
    if (!state.sourceProductId || sameStoreMembers.length === 0) return null;
    return (
      sameStoreMembers.find(
        (m) => m.source_product_id === state.sourceProductId,
      ) ?? null
    );
  }, [state.sourceProductId, sameStoreMembers]);

  const matchedCrossStoreMember = useMemo(() => {
    if (
      !state.sourceProductId ||
      matchedSameStoreMember ||
      otherStoreMembers.length === 0
    ) {
      return null;
    }
    return (
      otherStoreMembers.find(
        (m) => m.source_product_id === state.sourceProductId,
      ) ?? null
    );
  }, [state.sourceProductId, matchedSameStoreMember, otherStoreMembers]);

  // F03: Explicitly reconcile invalid, obsolete, or cross-store ?sourceProductId=
  // without issuing an invalid store-scoped performance query.
  const hasUnresolvedRequestedMember = Boolean(
    state.sourceProductId !== null &&
    detailQuery.data &&
    !matchedSameStoreMember,
  );

  useEffect(() => {
    if (
      !hasUnresolvedRequestedMember ||
      !state.sourceProductId ||
      !selectedStoreCode ||
      canonicalId === null
    ) {
      return;
    }
    const key = `${canonicalId}|${selectedStoreCode}|${state.sourceProductId}`;
    if (lastReconciledMemberKeyRef.current === key) {
      return;
    }
    lastReconciledMemberKeyRef.current = key;

    if (matchedCrossStoreMember) {
      setMemberNotice({
        key,
        crossStoreMember: matchedCrossStoreMember,
        message: `Requested member #${matchedCrossStoreMember.external_id} (${matchedCrossStoreMember.sku ?? "NO-SKU"}) belongs to store '${matchedCrossStoreMember.source_code}', not active store '${selectedStoreCode}'. Showing canonical group scope for '${selectedStoreCode}' instead.`,
      });
    } else {
      setMemberNotice({
        key,
        message: `Requested source product member #${state.sourceProductId} is not a confirmed listing of canonical product #${canonicalId} in store '${selectedStoreCode}'. Recovered to canonical group scope.`,
      });
    }
    updateUrlState({ sourceProductId: null }, { replace: true });
  }, [
    hasUnresolvedRequestedMember,
    state.sourceProductId,
    selectedStoreCode,
    canonicalId,
    matchedCrossStoreMember,
    updateUrlState,
  ]);

  // Also upgrade legacy ?member=<id> query parameter cleanly to canonical ?sourceProductId=<id>
  useEffect(() => {
    const rawParams = new URLSearchParams(location.search);
    if (rawParams.has("member") && !rawParams.has("sourceProductId")) {
      updateUrlState({}, { replace: true });
    }
  }, [location.search, updateUrlState]);

  // Gate performance query until ?sourceProductId= is verified as a confirmed same-store member
  const canQueryPerformance =
    capabilities.status === "ready" &&
    canonicalId !== null &&
    Boolean(selectedStoreCode) &&
    capabilities.channels.hasAnyTelemetry &&
    (state.sourceProductId === null ||
      (Boolean(detailQuery.data) && matchedSameStoreMember !== null));

  const performanceQuery = useUnifiedProductPerformanceQuery({
    canonicalProductId: canonicalId,
    sourceCode: selectedStoreCode,
    sourceProductId: matchedSameStoreMember?.source_product_id ?? null,
    dateFrom: state.dateFrom,
    dateTo: state.dateTo,
    ga4PropertyCode: boundGa4.active?.property_code ?? null,
    adsAccountCode: boundAds.active?.property_code ?? null,
    enabled: canQueryPerformance,
  });

  // Active member drives commercial header & snapshot card consistently (F03)
  const activeMember =
    matchedSameStoreMember ?? detailQuery.data?.selected_member;
  const isSingleMemberScope = matchedSameStoreMember !== null;

  // Push live detail + performance freshness & quality into ProvenanceDrawer
  useEffect(() => {
    const availabilities: ChannelAvailabilityEntry[] = [];
    if (
      performanceQuery.data?.gsc.availability &&
      capabilities.channels.hasGsc
    ) {
      availabilities.push({
        label: "Organic Search (GSC)",
        availability: performanceQuery.data.gsc.availability,
      });
    }
    if (
      performanceQuery.data?.ga4.availability &&
      capabilities.channels.hasGa4
    ) {
      availabilities.push({
        label: "Behavioral (GA4)",
        availability: performanceQuery.data.ga4.availability,
      });
    }
    if (
      performanceQuery.data?.ads?.availability &&
      capabilities.channels.hasAds
    ) {
      availabilities.push({
        label: "Paid Shopping (Google Ads)",
        availability: performanceQuery.data.ads.availability,
      });
    }

    const latestFetchAt = Math.max(
      detailQuery.dataUpdatedAt || 0,
      performanceQuery.dataUpdatedAt || 0,
    );
    const anyFetching = detailQuery.isFetching || performanceQuery.isFetching;
    const hasData = Boolean(detailQuery.data || performanceQuery.data);
    const anyStale = detailQuery.isStale || performanceQuery.isStale;

    const skuLabel = activeMember?.sku;
    const scopeLabel = canonicalId
      ? isSingleMemberScope && activeMember
        ? `Product #${canonicalId} · Member #${activeMember.external_id}${skuLabel ? ` (${skuLabel})` : ""}`
        : `Product #${canonicalId}${skuLabel ? ` (${skuLabel})` : ""}`
      : "Product Detail";

    setPageProvenance({
      scopeLabel,
      cacheState: anyFetching
        ? "fetching"
        : hasData
          ? anyStale
            ? "stale"
            : "fresh"
          : "unavailable",
      lastApiFetchAt: latestFetchAt > 0 ? latestFetchAt : null,
      lastSourceIngestionAt:
        detailQuery.data?.catalog_last_import_at ??
        performanceQuery.data?.quality?.freshness.catalog_last_import_at ??
        capabilities.selectedSource?.last_import_at ??
        null,
      quality: performanceQuery.data?.quality ?? null,
      channelAvailabilities: availabilities,
    });
  }, [
    canonicalId,
    activeMember,
    isSingleMemberScope,
    detailQuery.data,
    detailQuery.dataUpdatedAt,
    detailQuery.isFetching,
    detailQuery.isStale,
    performanceQuery.data,
    performanceQuery.dataUpdatedAt,
    performanceQuery.isFetching,
    performanceQuery.isStale,
    capabilities.channels.hasGsc,
    capabilities.channels.hasGa4,
    capabilities.channels.hasAds,
    capabilities.selectedSource?.last_import_at,
    setPageProvenance,
  ]);

  const buildMemberStoreHref = useCallback(
    (member: SourceProductMember) => {
      if (!canonicalId) return buildHref("/products");
      const sameStore = member.source_code === selectedStoreCode;
      return buildHref(`/products/${canonicalId}`, {
        store: member.source_code,
        scope: "selected_store",
        sourceProductId: member.source_product_id,
        ...(sameStore
          ? {}
          : { gscProperty: null, ga4Property: null, adsAccount: null }),
      });
    },
    [canonicalId, selectedStoreCode, buildHref],
  );

  const backHref = returnOrigin.returnTo ?? buildHref("/products");
  const backLabel = returnOrigin.returnLabel ?? "Products";
  const currentDetailHref = `${location.pathname}${location.search}`;

  if (canonicalId === null) {
    return (
      <AnalyticalState
        kind="error"
        title="Invalid canonical product identifier"
        description={`Canonical product identifier '${params.canonicalId ?? ""}' must be a positive integer.`}
        actionLabel="Return to Products"
        onAction={() => {
          window.location.assign(buildHref("/products"));
        }}
      />
    );
  }

  if (capabilities.status === "loading") {
    return (
      <AnalyticalState
        kind="loading"
        title="Loading authorized store capabilities…"
        description="Resolving store channel bindings before loading product detail."
      />
    );
  }

  if (capabilities.status === "no_sources") {
    return (
      <AnalyticalState
        kind="empty"
        title="No authorized catalog stores available"
        description="Cannot load product detail without an authorized catalog source."
      />
    );
  }

  if (detailQuery.isError) {
    const err = translateApiError(detailQuery.error);
    return (
      <Stack gap="md">
        <Group>
          <Button
            component={Link}
            to={backHref}
            size="xs"
            variant="subtle"
            leftSection={<ArrowLeft size={14} />}
          >
            Back to {backLabel}
          </Button>
        </Group>
        <AnalyticalState
          kind={
            err.kind === "unauthorized" || err.kind === "forbidden"
              ? "unauthorized"
              : "error"
          }
          title={
            err.status === 404
              ? `Product #${canonicalId} not found in ${capabilities.selectedSource?.name ?? selectedStoreCode}`
              : "Unable to load product detail"
          }
          error={err}
          actionLabel="Retry API request"
          onAction={() => void detailQuery.refetch()}
        />
      </Stack>
    );
  }

  if (detailQuery.isPending || !detailQuery.data || !activeMember) {
    return (
      <Stack gap="md">
        <Group>
          <Button
            component={Link}
            to={backHref}
            size="xs"
            variant="subtle"
            leftSection={<ArrowLeft size={14} />}
          >
            Back to {backLabel}
          </Button>
        </Group>
        <AnalyticalState
          kind="loading"
          title={`Loading product #${canonicalId}…`}
          description="Loading catalog snapshot, localized URLs, and channel performance observations."
        />
      </Stack>
    );
  }

  const detail = detailQuery.data;
  const decodedCanonicalTitle = decodeHtmlEntities(detail.canonical_title);
  const decodedActiveTitle = isSingleMemberScope
    ? decodeHtmlEntities(activeMember.title)
    : decodedCanonicalTitle;
  const showCanonicalSubtitle =
    isSingleMemberScope && decodedActiveTitle !== decodedCanonicalTitle;

  const perf = performanceQuery.data;
  const perfError = performanceQuery.isError
    ? translateApiError(performanceQuery.error)
    : null;
  const quality = perf?.quality ?? null;

  const ga4CurrencyMismatch =
    quality !== null && quality.currency_compatible === false;
  const ga4CurrencyNote = ga4CurrencyMismatch
    ? `Currency mismatch between catalog (${quality.catalog_currency}) and GA4 (${quality.ga4_currency ?? "unknown"}). GA4 Item Revenue is withheld.`
    : null;

  const adsCurrencyMismatch =
    quality !== null && quality.ads_currency_compatible === false;
  const adsCurrencyNote = adsCurrencyMismatch
    ? `Currency mismatch between catalog (${quality.catalog_currency}) and Google Ads (${quality.ads_currency ?? "unknown"}). Paid Shopping monetary metrics are withheld.`
    : null;

  const adsAmbiguous =
    (perf?.ads?.ambiguous_skus?.length ?? 0) > 0 ||
    perf?.ads?.availability.state === "observations_unmatched";
  const ga4Ambiguous =
    perf?.ga4.availability.state === "observations_unmatched";
  const hasTelemetry = capabilities.channels.hasAnyTelemetry;

  return (
    <Stack gap="md">
      {/* Return Navigation & Contextual Actions */}
      <Group justify="space-between" align="center" wrap="wrap" gap="xs">
        <Button
          component={Link}
          to={backHref}
          size="xs"
          variant="subtle"
          px={0}
          leftSection={<ArrowLeft size={14} />}
        >
          Back to {backLabel}
        </Button>

        <Group gap="xs" wrap="wrap">
          <Button
            size="xs"
            variant="default"
            leftSection={<Info size={14} />}
            onClick={() => openProvenance()}
          >
            Provenance &amp; Freshness
          </Button>
          <Button
            component={Link}
            to={buildHref("/compare", {
              compareMode: "products",
              compareIds: [detail.canonical_product_id],
              compareTarget: null,
              sourceProductId:
                matchedSameStoreMember?.source_product_id ?? null,
            })}
            state={{
              returnTo: currentDetailHref,
              returnLabel: decodedActiveTitle,
            }}
            size="xs"
            variant="default"
            leftSection={<GitCompareArrows size={14} />}
          >
            Compare with Another
          </Button>
          <Button
            component={Link}
            to={buildHref("/compare", {
              compareMode: "periods",
              compareTarget: detail.canonical_product_id,
              compareIds: [],
              sourceProductId:
                matchedSameStoreMember?.source_product_id ?? null,
            })}
            state={{
              returnTo: currentDetailHref,
              returnLabel: decodedActiveTitle,
            }}
            size="xs"
            variant="default"
            leftSection={<CalendarRange size={14} />}
          >
            Compare Periods
          </Button>
          <Button
            component={Link}
            to={buildHref("/compare", {
              compareMode: "cohort",
              compareTarget: detail.canonical_product_id,
              compareIds: [],
              sourceProductId:
                matchedSameStoreMember?.source_product_id ?? null,
            })}
            state={{
              returnTo: currentDetailHref,
              returnLabel: decodedActiveTitle,
            }}
            size="xs"
            variant="default"
            leftSection={<BarChart3 size={14} />}
          >
            Benchmark in Cohort
          </Button>
          {hasTelemetry && (
            <Button
              component={Link}
              to={buildHref(
                `/channels/${capabilities.channels.hasGsc ? "gsc" : capabilities.channels.hasGa4 ? "ga4" : "ads"}`,
                {
                  q: activeMember.sku ?? "",
                  page: 1,
                },
              )}
              state={{
                returnTo: currentDetailHref,
                returnLabel: decodedActiveTitle,
              }}
              size="xs"
              variant="default"
              leftSection={<Sparkles size={14} />}
            >
              Explore Channels
            </Button>
          )}
        </Group>
      </Group>

      {/* F03: Member Scope Reconciliation Alert */}
      {memberNotice && (
        <Alert
          role="status"
          withCloseButton
          closeButtonLabel="Dismiss member scope notice"
          onClose={() => setMemberNotice(null)}
          title="Product member scope reconciled"
          styles={{
            root: {
              backgroundColor: warnColors.bg,
              border: `1px solid ${warnColors.bd}`,
            },
            title: { color: warnColors.fg },
            message: { color: warnColors.fg },
          }}
        >
          <Group justify="space-between" align="center" wrap="wrap" gap="xs">
            <Text size="xs" style={{ color: warnColors.fg }}>
              {memberNotice.message}
            </Text>
            {memberNotice.crossStoreMember && (
              <Button
                component={Link}
                to={buildMemberStoreHref(memberNotice.crossStoreMember)}
                size="compact-xs"
                variant="default"
                rightSection={<ExternalLink size={12} />}
              >
                Inspect in {memberNotice.crossStoreMember.source_code}
              </Button>
            )}
          </Group>
        </Alert>
      )}

      {/* Product Identity & Scope Header */}
      <Paper withBorder p="md">
        <Group align="flex-start" wrap="nowrap" gap="md">
          {(() => {
            const detailThumbSrc =
              activeMember.primary_thumbnail_url ??
              activeMember.primary_image_url;
            const enlargeableMainUrl = activeMember.primary_image_url?.trim()
              ? activeMember.primary_image_url.trim()
              : null;

            const renderIdentityImage = (size: number, testId: string) => {
              const thumb = (
                <ProductThumbnail
                  src={detailThumbSrc}
                  alt={activeMember.primary_image_alt}
                  productTitle={decodedActiveTitle}
                  size={size}
                  decorative={Boolean(enlargeableMainUrl)}
                  loading="eager"
                  testId={testId}
                />
              );

              if (!enlargeableMainUrl) {
                return thumb;
              }

              return (
                <Tooltip label="Click to enlarge product image" withArrow>
                  <UnstyledButton
                    type="button"
                    onClick={() => setImageModalOpen(true)}
                    aria-label={`Enlarge product image for ${decodedActiveTitle}`}
                    data-testid={`${testId}-trigger`}
                    style={{
                      position: "relative",
                      display: "inline-flex",
                      borderRadius: size >= 96 ? 8 : 6,
                      cursor: "zoom-in",
                    }}
                  >
                    {thumb}
                    <Box
                      aria-hidden="true"
                      style={{
                        position: "absolute",
                        right: 4,
                        bottom: 4,
                        width: 20,
                        height: 20,
                        borderRadius: 4,
                        backgroundColor: dark
                          ? "rgba(15, 23, 42, 0.82)"
                          : "rgba(255, 255, 255, 0.9)",
                        border: `1px solid ${dark ? "#475569" : "#cbd5e1"}`,
                        display: "inline-flex",
                        alignItems: "center",
                        justifyContent: "center",
                        color: dark ? "#e2e8f0" : "#334155",
                      }}
                    >
                      <ZoomIn size={12} />
                    </Box>
                  </UnstyledButton>
                </Tooltip>
              );
            };

            return (
              <>
                <Box visibleFrom="sm" style={{ flexShrink: 0 }}>
                  {renderIdentityImage(128, "product-detail-image-desktop")}
                </Box>
                <Box hiddenFrom="sm" style={{ flexShrink: 0 }}>
                  {renderIdentityImage(72, "product-detail-image-mobile")}
                </Box>
              </>
            );
          })()}

          <Stack gap="sm" style={{ minWidth: 0, flex: 1 }}>
            <Group
              justify="space-between"
              align="flex-start"
              wrap="wrap"
              gap="sm"
            >
              <Stack gap={4} style={{ minWidth: 0, flex: "1 1 260px" }}>
                <Group gap="xs" wrap="wrap">
                  <Title order={2} size="h2">
                    {decodedActiveTitle}
                  </Title>
                  <SemanticPill
                    tone={getStockStatusTone(activeMember.stock_status)}
                  >
                    {formatStockStatusLabel(
                      activeMember.stock_status,
                      activeMember.stock_quantity,
                    )}
                  </SemanticPill>
                  {activeMember.status !== "publish" && (
                    <SemanticPill tone="neutral">
                      {formatProductStatusLabel(activeMember.status)}
                    </SemanticPill>
                  )}
                  {!isSingleMemberScope && sameStoreMembers.length > 1 && (
                    <SemanticPill tone="accent">
                      Canonical Group ({sameStoreMembers.length} listings in{" "}
                      {selectedStoreCode})
                    </SemanticPill>
                  )}
                  {isSingleMemberScope && (
                    <SemanticPill tone="accent">
                      Selected Member #{activeMember.external_id}
                    </SemanticPill>
                  )}
                </Group>

                {showCanonicalSubtitle && (
                  <Text size="xs" c="dimmed">
                    Canonical product: <strong>{decodedCanonicalTitle}</strong>{" "}
                    (#
                    {detail.canonical_product_id})
                  </Text>
                )}

                <Group gap="sm" wrap="wrap">
                  <Text size="xs" ff="monospace" c="dimmed">
                    {!isSingleMemberScope && sameStoreMembers.length > 1
                      ? "Representative SKU:"
                      : "SKU:"}{" "}
                    <strong>{activeMember.sku ?? "NO-SKU"}</strong>
                  </Text>
                  <Text size="xs" ff="monospace" c="dimmed">
                    Canonical #{detail.canonical_product_id}
                  </Text>
                  <Text size="xs" ff="monospace" c="dimmed">
                    {!isSingleMemberScope && sameStoreMembers.length > 1
                      ? `Representative #${activeMember.external_id}`
                      : `Source #${activeMember.external_id}`}{" "}
                    ({activeMember.source_code})
                  </Text>
                  {activeMember.permalink && (
                    <Anchor
                      href={activeMember.permalink}
                      target="_blank"
                      rel="noopener noreferrer"
                      size="xs"
                      style={{
                        color: linkColor,
                        display: "inline-flex",
                        alignItems: "center",
                        gap: 4,
                      }}
                    >
                      Storefront URL
                      <ExternalLink size={12} aria-hidden="true" />
                    </Anchor>
                  )}
                </Group>
              </Stack>

              {/* Product Scope (Same-Store Members Only) & GA4 Property Switchers */}
              <Group gap="xs" wrap="wrap" align="flex-end">
                {sameStoreMembers.length > 1 ? (
                  <Select
                    aria-label="Product scope"
                    label="Product Scope"
                    size="xs"
                    w={270}
                    value={
                      matchedSameStoreMember
                        ? String(matchedSameStoreMember.source_product_id)
                        : "canonical"
                    }
                    onChange={(val) => {
                      setMemberNotice(null);
                      if (!val || val === "canonical") {
                        updateUrlState({ sourceProductId: null });
                      } else {
                        const parsed = Number(val);
                        if (Number.isInteger(parsed) && parsed > 0) {
                          updateUrlState({ sourceProductId: parsed });
                        }
                      }
                    }}
                    data={[
                      {
                        value: "canonical",
                        label: `Canonical group (${sameStoreMembers.length} listings in ${selectedStoreCode})`,
                      },
                      ...sameStoreMembers.map((m) => ({
                        value: String(m.source_product_id),
                        label: `Member #${m.external_id} · ${m.sku ?? "NO-SKU"}`,
                      })),
                    ]}
                  />
                ) : (
                  <SemanticPill tone="neutral">
                    Scope: Single confirmed listing (#{activeMember.external_id}
                    )
                  </SemanticPill>
                )}

                {capabilities.channels.ga4.length > 1 && (
                  <Select
                    aria-label="GA4 property"
                    label="GA4 Property"
                    size="xs"
                    w={260}
                    value={boundGa4.active?.property_code ?? null}
                    onChange={(val) =>
                      updateUrlState({ ga4Property: val ?? null })
                    }
                    data={capabilities.channels.ga4.map((p) => ({
                      value: p.property_code,
                      label: formatPropertyOptionLabel(p),
                    }))}
                  />
                )}
              </Group>
            </Group>

            <Text size="xs" c="dimmed">
              <strong>Catalog snapshot:</strong>{" "}
              {formatIngestionTimestamp(detail.catalog_last_import_at)} —{" "}
              {detail.catalog_freshness_note}
            </Text>
          </Stack>
        </Group>
      </Paper>

      {/* Active Analytical Caveats Banner (Ambiguity / Currency Mismatch) */}
      {(ga4Ambiguous ||
        adsAmbiguous ||
        ga4CurrencyMismatch ||
        adsCurrencyMismatch) && (
        <Alert
          role="status"
          icon={<ShieldAlert size={16} />}
          title="Attribution Caveats Active for This Product"
          styles={{
            root: {
              backgroundColor: warnColors.bg,
              border: `1px solid ${warnColors.bd}`,
            },
            title: { color: warnColors.fg },
            message: { color: warnColors.fg },
            icon: { color: warnColors.fg },
          }}
        >
          <Stack gap={4}>
            {ga4Ambiguous && perf?.ga4.availability.note && (
              <Text size="xs" style={{ color: warnColors.fg }}>
                • <strong>GA4 Ambiguous Identity:</strong>{" "}
                {perf.ga4.availability.note}
              </Text>
            )}
            {adsAmbiguous && perf?.ads?.availability.note && (
              <Text size="xs" style={{ color: warnColors.fg }}>
                • <strong>Google Ads Ambiguous Identity:</strong>{" "}
                {perf.ads.availability.note}
              </Text>
            )}
            {ga4CurrencyMismatch && ga4CurrencyNote && (
              <Text size="xs" style={{ color: warnColors.fg }}>
                • <strong>GA4 Currency Withholding:</strong> {ga4CurrencyNote}
              </Text>
            )}
            {adsCurrencyMismatch && adsCurrencyNote && (
              <Text size="xs" style={{ color: warnColors.fg }}>
                • <strong>Google Ads Currency Withholding:</strong>{" "}
                {adsCurrencyNote}
              </Text>
            )}
            {(ga4Ambiguous || adsAmbiguous) && (
              <Group gap="xs" pt={4} wrap="wrap">
                {activeMember.sku && (
                  <Button
                    component={Link}
                    to={buildHref("/products", {
                      q: activeMember.sku,
                      page: 1,
                    })}
                    state={{
                      returnTo: `${location.pathname}${location.search}`,
                      returnLabel: `Product #${detail.canonical_product_id}`,
                    }}
                    size="compact-xs"
                    variant="default"
                  >
                    Filter Duplicate SKU &lsquo;{activeMember.sku}&rsquo;
                  </Button>
                )}
                <Button
                  component={Link}
                  to={buildHref("/stewardship", {
                    q: activeMember.sku ?? "",
                    page: 1,
                  })}
                  state={{
                    returnTo: `${location.pathname}${location.search}`,
                    returnLabel: `Product #${detail.canonical_product_id}`,
                  }}
                  size="compact-xs"
                  variant="default"
                >
                  Review in Data Stewardship
                </Button>
              </Group>
            )}
          </Stack>
        </Alert>
      )}

      {/* Performance Error (Detail Still Preserved Above) */}
      {perfError && (
        <AnalyticalState
          kind={
            perfError.kind === "unauthorized" || perfError.kind === "forbidden"
              ? "unauthorized"
              : "error"
          }
          title="Unable to load channel performance observations"
          error={perfError}
          actionLabel="Retry performance query"
          onAction={() => void performanceQuery.refetch()}
        />
      )}

      {/* Isolated 4-Grain KPI Cards */}
      <ProductDetailKpiGrid
        detail={detail}
        activeMember={activeMember}
        isSingleMemberScope={isSingleMemberScope}
        sameStoreMemberCount={sameStoreMembers.length}
        capabilities={capabilities}
        performance={perf}
        isPerformancePending={performanceQuery.isPending}
        ga4Ambiguous={ga4Ambiguous}
        adsAmbiguous={adsAmbiguous}
        ga4CurrencyMismatch={ga4CurrencyMismatch}
        ga4CurrencyNote={ga4CurrencyNote}
        adsCurrencyMismatch={adsCurrencyMismatch}
        adsCurrencyNote={adsCurrencyNote}
        gscChannelHref={
          capabilities.channels.hasGsc
            ? buildHref("/channels/gsc", {
                q: activeMember.sku ?? "",
                page: 1,
              })
            : undefined
        }
        ga4ChannelHref={
          capabilities.channels.hasGa4
            ? buildHref("/channels/ga4", {
                q: activeMember.sku ?? "",
                page: 1,
                channelView: ga4Ambiguous ? "observations" : "products",
                matchStatus: ga4Ambiguous ? "ambiguous" : null,
              })
            : undefined
        }
        adsChannelHref={
          capabilities.channels.hasAds
            ? buildHref("/channels/ads", {
                q: activeMember.sku ?? "",
                page: 1,
                matchStatus: adsAmbiguous ? "ambiguous" : null,
              })
            : undefined
        }
        returnTo={currentDetailHref}
        returnLabel={decodedActiveTitle}
        onInspectProvenance={openProvenance}
      />

      {/* Catalog-Only Mode Honest Notice */}
      {!hasTelemetry && (
        <Paper withBorder p="md">
          <Text size="xs" c="dimmed">
            <strong>Commercial Catalog Mode:</strong> No Organic Search, GA4, or
            Paid Shopping properties are configured for{" "}
            <strong>{capabilities.selectedSource?.name}</strong>. Channel KPIs
            and trend charts are hidden; catalog snapshots, localized URLs, and
            confirmed members remain available below.
          </Text>
        </Paper>
      )}

      {/* Supporting Evidence Tabs */}
      {selectedStoreCode && (
        <ProductEvidenceTabs
          detail={detail}
          activeMember={activeMember}
          selectedStoreCode={selectedStoreCode}
          isSingleMemberScope={isSingleMemberScope}
          capabilities={capabilities}
          performance={perf}
          isPerformancePending={performanceQuery.isPending}
          quality={quality}
          adsCurrencyMismatch={adsCurrencyMismatch}
          buildMemberStoreHref={buildMemberStoreHref}
        />
      )}

      {/* Optional On-Demand Full-Size Product Image Modal */}
      {(() => {
        const fullImageUrl = activeMember.primary_image_url?.trim() || null;
        if (!fullImageUrl) return null;
        const isBroken = modalFailedSrc === fullImageUrl;
        return (
          <Modal
            opened={imageModalOpen}
            onClose={() => setImageModalOpen(false)}
            title={decodedActiveTitle}
            size="xl"
            centered
            closeButtonProps={{ "aria-label": "Close enlarged product image" }}
          >
            {isBroken ? (
              <Stack
                align="center"
                gap="xs"
                py="xl"
                data-testid="product-detail-enlarged-fallback"
              >
                <ImageOff size={32} aria-hidden="true" />
                <Text size="sm" c="dimmed">
                  Full-size image could not be loaded.
                </Text>
              </Stack>
            ) : (
              <Box py="xs">
                <img
                  src={fullImageUrl}
                  alt={
                    activeMember.primary_image_alt?.trim() || decodedActiveTitle
                  }
                  decoding="async"
                  referrerPolicy="no-referrer"
                  data-testid="product-detail-enlarged-image"
                  onError={() => setModalFailedSrc(fullImageUrl)}
                  style={{
                    maxWidth: "100%",
                    maxHeight: "75vh",
                    width: "auto",
                    height: "auto",
                    objectFit: "contain",
                    display: "block",
                    margin: "0 auto",
                    borderRadius: 6,
                  }}
                />
              </Box>
            )}
          </Modal>
        );
      })()}
    </Stack>
  );
}
