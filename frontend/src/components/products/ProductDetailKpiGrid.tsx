import {
  Anchor,
  Group,
  Paper,
  SimpleGrid,
  Stack,
  Text,
  Tooltip,
  useComputedColorScheme,
} from "@mantine/core";
import { Link } from "react-router";
import {
  type SourceProductMember,
  type UnifiedProductDetail,
  type UnifiedProductPerformance,
  findDuplicateCategoryNames,
  formatCategoryDisplayLabel,
} from "../../api/intelligence";
import {
  decodeHtmlEntities,
  deriveChannelMetricStatus,
  formatAnalyticalValue,
  formatAvailabilityStateLabel,
  formatIngestionTimestamp,
} from "../../domain/analyticalFormat";
import type { StoreCapabilities } from "../../domain/capabilities";
import { formatPriceTaxBasis } from "../../domain/priceTaxBasis";
import {
  type MetricProvenancePayload,
  MetricValue,
} from "../analytical/MetricValue";
import { SemanticPill } from "../analytical/SemanticPill";

export interface ProductDetailKpiGridProps {
  detail: UnifiedProductDetail;
  activeMember: SourceProductMember;
  isSingleMemberScope: boolean;
  sameStoreMemberCount: number;
  capabilities: StoreCapabilities;
  performance: UnifiedProductPerformance | undefined;
  isPerformancePending: boolean;
  ga4Ambiguous: boolean;
  adsAmbiguous: boolean;
  ga4CurrencyMismatch: boolean;
  ga4CurrencyNote: string | null;
  adsCurrencyMismatch: boolean;
  adsCurrencyNote: string | null;
  gscChannelHref?: string;
  ga4ChannelHref?: string;
  adsChannelHref?: string;
  returnTo?: string;
  returnLabel?: string;
  onInspectProvenance: (payload: MetricProvenancePayload) => void;
}

export function ProductDetailKpiGrid({
  detail,
  activeMember,
  isSingleMemberScope,
  sameStoreMemberCount,
  capabilities,
  performance,
  isPerformancePending,
  ga4Ambiguous,
  adsAmbiguous,
  ga4CurrencyMismatch,
  ga4CurrencyNote,
  adsCurrencyMismatch,
  adsCurrencyNote,
  gscChannelHref,
  ga4ChannelHref,
  adsChannelHref,
  returnTo,
  returnLabel,
  onInspectProvenance,
}: ProductDetailKpiGridProps) {
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const linkColor = scheme === "dark" ? "#93c5fd" : "#1d4ed8";
  const hasTelemetry = capabilities.channels.hasAnyTelemetry;
  const ga4Currency = performance?.ga4.currency_code ?? activeMember.currency;
  const adsCurrency = performance?.ads?.currency_code ?? activeMember.currency;

  const isRepresentativeMultiMember =
    !isSingleMemberScope && sameStoreMemberCount > 1;

  const commercialCardHeading = isSingleMemberScope
    ? "Selected Member Snapshot"
    : isRepresentativeMultiMember
      ? "Representative Listing Snapshot"
      : "Catalog Snapshot";

  const categoriesLabel = (() => {
    if (isSingleMemberScope) {
      return activeMember.category_name
        ? decodeHtmlEntities(activeMember.category_name)
        : "Uncategorized";
    }
    const opts = detail.category_options ?? [];
    if (opts.length > 0) {
      const dupDisplayTexts = findDuplicateCategoryNames(opts);
      return opts
        .map((opt) => formatCategoryDisplayLabel(opt, dupDisplayTexts))
        .join(", ");
    }
    const fallbackNames =
      detail.categories && detail.categories.length > 0
        ? detail.categories
        : activeMember.category_name
          ? [activeMember.category_name]
          : ["Uncategorized"];
    return Array.from(
      new Set(fallbackNames.map((c) => decodeHtmlEntities(c))),
    ).join(", ");
  })();

  const priceTaxPresentation = formatPriceTaxBasis(
    activeMember.price_tax_basis,
    activeMember.price_tax_basis_provenance,
  );

  return (
    <SimpleGrid
      cols={{ base: 1, sm: 2, lg: hasTelemetry ? 4 : 1 }}
      spacing="md"
    >
      {/* Grain 1: Point-in-Time Commercial Snapshot */}
      <Paper withBorder p="md">
        <Stack gap="xs">
          <Group justify="space-between" gap="xs">
            <Text size="xs" fw={700} tt="uppercase" c="dimmed">
              {commercialCardHeading}
            </Text>
            <SemanticPill tone={isSingleMemberScope ? "accent" : "neutral"}>
              {isSingleMemberScope
                ? `Member #${activeMember.external_id}`
                : isRepresentativeMultiMember
                  ? `Rep. #${activeMember.external_id}`
                  : "Point-in-time"}
            </SemanticPill>
          </Group>

          <Group justify="space-between" gap="xs" wrap="nowrap">
            <Group gap={6} wrap="nowrap">
              <Text size="xs" c="dimmed">
                Snapshot Price
              </Text>
              <Tooltip
                label={priceTaxPresentation.tooltip}
                multiline
                maw={300}
                withArrow
              >
                <span style={{ display: "inline-flex" }}>
                  <SemanticPill tone={priceTaxPresentation.tone}>
                    {priceTaxPresentation.shortLabel}
                  </SemanticPill>
                </span>
              </Tooltip>
            </Group>
            <Text size="sm" fw={700} className="pip-tabular">
              {formatAnalyticalValue(
                activeMember.price_amount,
                "currency",
                activeMember.currency,
              )}
            </Text>
          </Group>

          <Group justify="space-between">
            <Text size="xs" c="dimmed">
              Regular / Sale Snapshot
            </Text>
            <Text size="xs" className="pip-tabular" c="dimmed">
              {formatAnalyticalValue(
                activeMember.regular_price_amount,
                "currency",
                activeMember.currency,
              )}{" "}
              /{" "}
              {activeMember.sale_price_amount
                ? formatAnalyticalValue(
                    activeMember.sale_price_amount,
                    "currency",
                    activeMember.currency,
                  )
                : "—"}
            </Text>
          </Group>

          <Group justify="space-between" align="flex-start" gap="xs">
            <Text size="xs" c="dimmed" style={{ flexShrink: 0 }}>
              Categories
            </Text>
            <Tooltip
              label={categoriesLabel}
              multiline
              maw={340}
              withArrow
              disabled={categoriesLabel.length < 40}
            >
              <Text size="xs" ta="right" lineClamp={2}>
                {categoriesLabel}
              </Text>
            </Tooltip>
          </Group>

          <Group justify="space-between">
            <Text size="xs" c="dimmed">
              Catalog Modified
            </Text>
            <Text size="xs" className="pip-tabular" c="dimmed">
              {formatIngestionTimestamp(activeMember.source_modified_at)}
            </Text>
          </Group>

          <Text size="xs" c="dimmed">
            {isRepresentativeMultiMember
              ? `Representative listing (#${activeMember.external_id}, SKU ${activeMember.sku ?? "NO-SKU"}). Channel cards aggregate all ${sameStoreMemberCount} confirmed listings in this store; choose a single listing above to inspect member-specific price, stock, and performance.`
              : "Imported catalog snapshot; does not reflect live storefront inventory or checkout pricing."}
          </Text>
        </Stack>
      </Paper>

      {/* Grain 2: Organic Search (GSC) */}
      {capabilities.channels.hasGsc && (
        <Paper withBorder p="md">
          <Stack gap="xs">
            <Group justify="space-between" gap="xs">
              <Text size="xs" fw={700} tt="uppercase" c="dimmed">
                Organic Search (GSC)
              </Text>
              {performance && (
                <SemanticPill
                  tone={
                    formatAvailabilityStateLabel(
                      performance.gsc.availability.state,
                    ).tone
                  }
                >
                  {
                    formatAvailabilityStateLabel(
                      performance.gsc.availability.state,
                    ).label
                  }
                </SemanticPill>
              )}
            </Group>

            {isPerformancePending ? (
              <Text size="xs" c="dimmed">
                Loading GSC observations…
              </Text>
            ) : performance ? (
              <>
                {(
                  [
                    {
                      label: "Clicks",
                      value: performance.gsc.clicks,
                      unit: "count" as const,
                    },
                    {
                      label: "Impressions",
                      value: performance.gsc.impressions,
                      unit: "count" as const,
                    },
                    {
                      label: "CTR",
                      value: performance.gsc.ctr,
                      unit: "ratio" as const,
                    },
                    {
                      label: "Avg Position",
                      value: performance.gsc.avg_position,
                      unit: "rank" as const,
                    },
                  ] as const
                ).map((row) => {
                  const derived = deriveChannelMetricStatus({
                    value: row.value,
                    availabilityState: performance.gsc.availability.state,
                    availabilityNote: performance.gsc.availability.note,
                  });
                  return (
                    <Group key={row.label} justify="space-between">
                      <Text size="xs" c="dimmed">
                        {row.label}
                      </Text>
                      <MetricValue
                        value={row.value}
                        status={derived.status}
                        unit={row.unit}
                        metricLabel={`GSC ${row.label}`}
                        reason={derived.reason}
                        onInspectProvenance={onInspectProvenance}
                      />
                    </Group>
                  );
                })}
                {gscChannelHref && (
                  <Anchor
                    component={Link}
                    to={gscChannelHref}
                    state={returnTo ? { returnTo, returnLabel } : undefined}
                    size="xs"
                    fw={600}
                    style={{ color: linkColor }}
                  >
                    View in GSC →
                  </Anchor>
                )}
              </>
            ) : null}
          </Stack>
        </Paper>
      )}

      {/* Grain 3: Behavioral (GA4) */}
      {capabilities.channels.hasGa4 && (
        <Paper withBorder p="md">
          <Stack gap="xs">
            <Group justify="space-between" gap="xs">
              <Text size="xs" fw={700} tt="uppercase" c="dimmed">
                Behavioral (GA4)
              </Text>
              {performance && (
                <SemanticPill
                  tone={
                    formatAvailabilityStateLabel(
                      performance.ga4.availability.state,
                    ).tone
                  }
                >
                  {
                    formatAvailabilityStateLabel(
                      performance.ga4.availability.state,
                    ).label
                  }
                </SemanticPill>
              )}
            </Group>

            {isPerformancePending ? (
              <Text size="xs" c="dimmed">
                Loading GA4 observations…
              </Text>
            ) : performance ? (
              <>
                {(
                  [
                    {
                      label: "Items Viewed",
                      value: performance.ga4.items_viewed,
                      unit: "count" as const,
                      isMoney: false,
                    },
                    {
                      label: "Add to Cart",
                      value: performance.ga4.items_added_to_cart,
                      unit: "count" as const,
                      isMoney: false,
                    },
                    {
                      label: "Items Purchased",
                      value: performance.ga4.items_purchased,
                      unit: "count" as const,
                      isMoney: false,
                    },
                    {
                      label: "GA4 Item Revenue",
                      value: performance.ga4.item_revenue,
                      unit: "currency" as const,
                      isMoney: true,
                    },
                  ] as const
                ).map((row) => {
                  const derived = deriveChannelMetricStatus({
                    value: row.value,
                    availabilityState: performance.ga4.availability.state,
                    availabilityNote: performance.ga4.availability.note,
                    isAmbiguousSku: ga4Ambiguous,
                    isCurrencyWithheld: row.isMoney && ga4CurrencyMismatch,
                    currencyNote: ga4CurrencyNote,
                  });
                  return (
                    <Group key={row.label} justify="space-between">
                      <Text size="xs" c="dimmed">
                        {row.label}
                      </Text>
                      <MetricValue
                        value={row.value}
                        status={derived.status}
                        unit={row.unit}
                        currency={ga4Currency}
                        metricLabel={row.label}
                        reason={derived.reason}
                        onInspectProvenance={onInspectProvenance}
                      />
                    </Group>
                  );
                })}
                <Group justify="space-between" gap="xs" wrap="wrap">
                  <Text size="xs" c="dimmed">
                    Event-based analytics (distinct from WooCommerce orders).
                  </Text>
                  {ga4ChannelHref && (
                    <Anchor
                      component={Link}
                      to={ga4ChannelHref}
                      state={returnTo ? { returnTo, returnLabel } : undefined}
                      size="xs"
                      fw={600}
                      style={{ color: linkColor }}
                    >
                      View in GA4 →
                    </Anchor>
                  )}
                </Group>
              </>
            ) : null}
          </Stack>
        </Paper>
      )}

      {/* Grain 4: Paid Shopping (Google Ads) */}
      {capabilities.channels.hasAds && (
        <Paper withBorder p="md">
          <Stack gap="xs">
            <Group justify="space-between" gap="xs">
              <Text size="xs" fw={700} tt="uppercase" c="dimmed">
                Paid Shopping (Ads)
              </Text>
              {performance?.ads && (
                <SemanticPill
                  tone={
                    formatAvailabilityStateLabel(
                      performance.ads.availability.state,
                    ).tone
                  }
                >
                  {
                    formatAvailabilityStateLabel(
                      performance.ads.availability.state,
                    ).label
                  }
                </SemanticPill>
              )}
            </Group>

            {isPerformancePending ? (
              <Text size="xs" c="dimmed">
                Loading Google Ads observations…
              </Text>
            ) : performance?.ads ? (
              <>
                {(
                  [
                    {
                      label: "Spend",
                      value: performance.ads.cost,
                      unit: "currency" as const,
                      subCent: true,
                      isMoney: true,
                    },
                    {
                      label: "Clicks",
                      value: performance.ads.clicks,
                      unit: "count" as const,
                      subCent: false,
                      isMoney: false,
                    },
                    {
                      label: "Ads Attributed Conv. Value",
                      value: performance.ads.conversion_value,
                      unit: "currency" as const,
                      subCent: true,
                      isMoney: true,
                    },
                    {
                      label: "ROAS",
                      value: performance.ads.roas,
                      unit: "roas" as const,
                      subCent: false,
                      isMoney: false,
                    },
                  ] as const
                ).map((row) => {
                  const derived = deriveChannelMetricStatus({
                    value: row.value,
                    availabilityState: performance.ads?.availability.state,
                    availabilityNote: performance.ads?.availability.note,
                    isAmbiguousSku: adsAmbiguous,
                    isCurrencyWithheld: row.isMoney && adsCurrencyMismatch,
                    currencyNote: adsCurrencyNote,
                  });
                  return (
                    <Group key={row.label} justify="space-between">
                      <Text size="xs" c="dimmed">
                        {row.label}
                      </Text>
                      <MetricValue
                        value={row.value}
                        status={derived.status}
                        unit={row.unit}
                        currency={adsCurrency}
                        subCentPrecision={row.subCent}
                        metricLabel={`Google Ads ${row.label}`}
                        reason={derived.reason}
                        onInspectProvenance={onInspectProvenance}
                      />
                    </Group>
                  );
                })}
                <Group justify="space-between" gap="xs" wrap="wrap">
                  <Text size="xs" c="dimmed">
                    SKU-attributed Shopping totals; residual campaign spend
                    excluded.
                  </Text>
                  {adsChannelHref && (
                    <Anchor
                      component={Link}
                      to={adsChannelHref}
                      state={returnTo ? { returnTo, returnLabel } : undefined}
                      size="xs"
                      fw={600}
                      style={{ color: linkColor }}
                    >
                      View in Ads →
                    </Anchor>
                  )}
                </Group>
              </>
            ) : (
              <Text size="xs" c="dimmed">
                No Google Ads observations available for this store.
              </Text>
            )}
          </Stack>
        </Paper>
      )}
    </SimpleGrid>
  );
}
