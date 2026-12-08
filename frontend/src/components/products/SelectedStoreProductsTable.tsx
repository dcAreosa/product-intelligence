import {
  Anchor,
  Box,
  Button,
  Checkbox,
  Group,
  Paper,
  Stack,
  Table,
  Text,
  Tooltip,
  UnstyledButton,
  useComputedColorScheme,
} from "@mantine/core";
import {
  type ColumnDef,
  type VisibilityState,
  flexRender,
  getCoreRowModel,
  useReactTable,
} from "@tanstack/react-table";
import { ArrowDown, ArrowUp, ArrowUpDown, ExternalLink } from "lucide-react";
import { useMemo } from "react";
import { Link } from "react-router";
import type {
  AnalyticalQuality,
  IntelligenceSortField,
  SortDirection,
  SourceAvailability,
  UnifiedProductListItem,
} from "../../api/intelligence";
import {
  decodeHtmlEntities,
  deriveChannelMetricStatus,
  formatAnalyticalValue,
  formatProductStatusLabel,
  formatStockStatusLabel,
  getStockStatusTone,
} from "../../domain/analyticalFormat";
import type { StoreCapabilities } from "../../domain/capabilities";
import {
  type PriceTaxBasis,
  formatPriceTaxBasis,
} from "../../domain/priceTaxBasis";
import { MAX_COMPARE_PRODUCTS } from "../../routing/urlState";
import {
  type MetricProvenancePayload,
  MetricValue,
} from "../analytical/MetricValue";
import { SemanticPill } from "../analytical/SemanticPill";
import { ProductThumbnail } from "./ProductThumbnail";

export type ColumnPreset = "all" | "commercial" | "gsc" | "ga4" | "ads";

export interface SelectedStoreProductsTableProps {
  items: UnifiedProductListItem[];
  capabilities: StoreCapabilities;
  columnPreset: ColumnPreset;
  sortBy: IntelligenceSortField;
  sortDir: SortDirection;
  onSortChange: (field: IntelligenceSortField) => void;
  buildDetailHref: (canonicalProductId: number) => string;
  returnTo: string;
  gscAvailability?: SourceAvailability | null;
  ga4Availability?: SourceAvailability | null;
  adsAvailability?: SourceAvailability | null;
  quality?: AnalyticalQuality | null;
  onInspectProvenance: (payload: MetricProvenancePayload) => void;
  selectedCompareIds: number[];
  onToggleCompareId: (item: UnifiedProductListItem) => void;
  priceTaxBasis?: PriceTaxBasis | null;
  priceTaxBasisProvenance?: string | null;
}

function SortHeaderButton({
  label,
  field,
  activeField,
  activeDir,
  align = "left",
  onSort,
}: {
  label: string;
  field: IntelligenceSortField;
  activeField: IntelligenceSortField;
  activeDir: SortDirection;
  align?: "left" | "right";
  onSort: (field: IntelligenceSortField) => void;
}) {
  const isActive = activeField === field;
  const Icon = !isActive
    ? ArrowUpDown
    : activeDir === "asc"
      ? ArrowUp
      : ArrowDown;

  return (
    <UnstyledButton
      type="button"
      onClick={() => onSort(field)}
      aria-label={`Sort by ${label}${isActive ? ` (currently ${activeDir === "asc" ? "ascending" : "descending"})` : ""}`}
      style={{
        display: "inline-flex",
        alignItems: "center",
        justifyContent: align === "right" ? "flex-end" : "flex-start",
        gap: 4,
        fontSize: "0.75rem",
        fontWeight: 700,
        whiteSpace: "nowrap",
        width: "100%",
      }}
    >
      <span>{label}</span>
      <Icon size={13} aria-hidden="true" />
    </UnstyledButton>
  );
}

export function SelectedStoreProductsTable({
  items,
  capabilities,
  columnPreset,
  sortBy,
  sortDir,
  onSortChange,
  buildDetailHref,
  returnTo,
  gscAvailability,
  ga4Availability,
  adsAvailability,
  quality,
  onInspectProvenance,
  selectedCompareIds,
  onToggleCompareId,
  priceTaxBasis,
  priceTaxBasisProvenance,
}: SelectedStoreProductsTableProps) {
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";
  const linkColor = dark ? "#93c5fd" : "#1d4ed8";
  const priceTaxPresentation = useMemo(
    () => formatPriceTaxBasis(priceTaxBasis, priceTaxBasisProvenance),
    [priceTaxBasis, priceTaxBasisProvenance],
  );

  const hasGsc = capabilities.channels.hasGsc;
  const hasGa4 = capabilities.channels.hasGa4;
  const hasAds = capabilities.channels.hasAds;

  const ga4CurrencyMismatch =
    quality !== null &&
    quality !== undefined &&
    quality.currency_compatible === false;
  const ga4Currency = quality?.ga4_currency ?? "EUR";
  const ga4CurrencyNote = ga4CurrencyMismatch
    ? `Currency mismatch between catalog (${quality.catalog_currency}) and GA4 (${quality.ga4_currency ?? "unknown"}). GA4 Item Revenue is withheld.`
    : null;
  const adsCurrencyMismatch =
    quality !== null &&
    quality !== undefined &&
    quality.ads_currency_compatible === false;
  const adsCurrency = quality?.ads_currency ?? "EUR";
  const adsCurrencyNote = adsCurrencyMismatch
    ? `Currency mismatch between catalog (${quality.catalog_currency}) and Google Ads (${quality.ads_currency ?? "unknown"}). Paid Shopping monetary metrics are withheld.`
    : null;

  const columnVisibility = useMemo<VisibilityState>(() => {
    const showCommercial =
      columnPreset === "all" || columnPreset === "commercial";
    const showGsc =
      hasGsc && (columnPreset === "all" || columnPreset === "gsc");
    const showGa4 =
      hasGa4 && (columnPreset === "all" || columnPreset === "ga4");
    const showAds =
      hasAds && (columnPreset === "all" || columnPreset === "ads");

    return {
      select: true,
      product: true,
      category: showCommercial,
      price: true,
      stock: true,
      gsc_clicks: showGsc,
      gsc_impressions: showGsc,
      gsc_ctr: hasGsc && columnPreset === "gsc",
      gsc_position: hasGsc && columnPreset === "gsc",
      ga4_items_viewed: showGa4,
      ga4_items_added_to_cart: hasGa4 && columnPreset === "ga4",
      ga4_items_purchased: hasGa4 && columnPreset === "ga4",
      ga4_item_revenue: showGa4,
      ads_cost: showAds,
      ads_clicks: hasAds && columnPreset === "ads",
      ads_cpc: hasAds && columnPreset === "ads",
      ads_conversion_value: hasAds && columnPreset === "ads",
      ads_roas: showAds,
    };
  }, [columnPreset, hasGsc, hasGa4, hasAds]);

  const selectedIdSet = useMemo(
    () => new Set(selectedCompareIds),
    [selectedCompareIds],
  );
  const atMaxCompare = selectedCompareIds.length >= MAX_COMPARE_PRODUCTS;

  const columns = useMemo<ColumnDef<UnifiedProductListItem>[]>(
    () => [
      {
        id: "select",
        header: () => (
          <Tooltip
            label={`Select 2–${MAX_COMPARE_PRODUCTS} same-store products to compare`}
          >
            <Text span size="xs" fw={700} aria-label="Compare selection">
              Cmp
            </Text>
          </Tooltip>
        ),
        meta: { align: "left" },
        cell: ({ row }) => {
          const item = row.original;
          const checked = selectedIdSet.has(item.canonical_product_id);
          const disabled = !checked && atMaxCompare;
          const decodedTitle = decodeHtmlEntities(item.canonical_title);
          const checkbox = (
            <Checkbox
              size="xs"
              checked={checked}
              disabled={disabled}
              onChange={() => onToggleCompareId(item)}
              aria-label={
                checked
                  ? `Deselect ${decodedTitle} from comparison`
                  : `Select ${decodedTitle} for comparison`
              }
            />
          );
          return disabled ? (
            <Tooltip
              label={`Maximum ${MAX_COMPARE_PRODUCTS} products selected for comparison`}
            >
              <span>{checkbox}</span>
            </Tooltip>
          ) : (
            checkbox
          );
        },
      },
      {
        id: "product",
        header: () => (
          <SortHeaderButton
            label="Product / Identity"
            field="title"
            activeField={sortBy}
            activeDir={sortDir}
            onSort={onSortChange}
          />
        ),
        meta: { sortField: "title" as IntelligenceSortField, align: "left" },
        cell: ({ row }) => {
          const item = row.original;
          const decodedTitle = decodeHtmlEntities(item.canonical_title);
          const hasAmbiguousSku =
            item.ga4_availability === "observations_unmatched" ||
            item.ads_availability === "observations_unmatched";
          const detailHref = buildDetailHref(item.canonical_product_id);

          return (
            <Group gap={8} wrap="nowrap" align="flex-start" miw={188}>
              <ProductThumbnail
                src={item.primary_thumbnail_url}
                size={40}
                decorative
                testId={`product-thumb-${item.source_product_id}`}
              />
              <Stack gap={2} style={{ minWidth: 0, flex: 1 }}>
                <Anchor
                  component={Link}
                  to={detailHref}
                  state={{ returnTo, returnLabel: "Products" }}
                  size="xs"
                  fw={600}
                  style={{ color: linkColor, lineHeight: 1.3 }}
                >
                  {decodedTitle}
                </Anchor>
                <Group gap={6} wrap="wrap">
                  <Text size="xs" ff="monospace" c="dimmed">
                    {item.sku ?? "NO-SKU"}
                  </Text>
                  <Text size="xs" c="dimmed" className="pip-tabular">
                    · #{item.external_id}
                  </Text>
                  {item.confirmed_member_count > 1 && (
                    <SemanticPill tone="accent">
                      {item.confirmed_member_count} members
                    </SemanticPill>
                  )}
                  {hasAmbiguousSku && (
                    <SemanticPill tone="warn">Ambiguous SKU</SemanticPill>
                  )}
                </Group>
              </Stack>
            </Group>
          );
        },
      },
      {
        id: "category",
        header: () => (
          <Text span size="xs" fw={700}>
            Category
          </Text>
        ),
        meta: { align: "left" },
        cell: ({ row }) => (
          <Text size="xs" c="dimmed" miw={72}>
            {row.original.category_name
              ? decodeHtmlEntities(row.original.category_name)
              : "Uncategorized"}
          </Text>
        ),
      },
      {
        id: "price",
        header: () => (
          <Stack gap={1} align="flex-end">
            <SortHeaderButton
              label="Snapshot Price"
              field="price"
              activeField={sortBy}
              activeDir={sortDir}
              align="right"
              onSort={onSortChange}
            />
            <Tooltip
              label={priceTaxPresentation.tooltip}
              multiline
              maw={300}
              withArrow
            >
              <Text
                size="10px"
                c="dimmed"
                fw={500}
                style={{
                  textTransform: "none",
                  letterSpacing: 0,
                  cursor: "help",
                  whiteSpace: "nowrap",
                }}
              >
                {priceTaxPresentation.shortLabel}
              </Text>
            </Tooltip>
          </Stack>
        ),
        meta: { sortField: "price" as IntelligenceSortField, align: "right" },
        cell: ({ row }) => {
          const item = row.original;
          return (
            <Text
              size="xs"
              fw={600}
              ta="right"
              className="pip-tabular"
              style={{ whiteSpace: "nowrap" }}
            >
              {formatAnalyticalValue(
                item.price_amount,
                "currency",
                item.currency,
              )}
            </Text>
          );
        },
      },
      {
        id: "stock",
        header: () => (
          <SortHeaderButton
            label="Snapshot Stock"
            field="stock_quantity"
            activeField={sortBy}
            activeDir={sortDir}
            align="left"
            onSort={onSortChange}
          />
        ),
        meta: {
          sortField: "stock_quantity" as IntelligenceSortField,
          align: "left",
        },
        cell: ({ row }) => {
          const item = row.original;
          return (
            <Stack gap={2}>
              <SemanticPill tone={getStockStatusTone(item.stock_status)}>
                {formatStockStatusLabel(item.stock_status, item.stock_quantity)}
              </SemanticPill>
              {item.status !== "publish" && (
                <Text size="xs" c="dimmed">
                  {formatProductStatusLabel(item.status)}
                </Text>
              )}
            </Stack>
          );
        },
      },
      {
        id: "gsc_clicks",
        header: () => (
          <SortHeaderButton
            label="GSC Clicks"
            field="gsc_clicks"
            activeField={sortBy}
            activeDir={sortDir}
            align="right"
            onSort={onSortChange}
          />
        ),
        meta: {
          sortField: "gsc_clicks" as IntelligenceSortField,
          align: "right",
        },
        cell: ({ row }) => {
          const item = row.original;
          const derived = deriveChannelMetricStatus({
            value: item.gsc_clicks,
            availabilityState: item.gsc_availability,
            availabilityNote: gscAvailability?.note,
          });
          return (
            <Box ta="right">
              <MetricValue
                value={item.gsc_clicks}
                status={derived.status}
                unit="count"
                metricLabel="GSC Clicks"
                reason={derived.reason}
                onInspectProvenance={onInspectProvenance}
              />
            </Box>
          );
        },
      },
      {
        id: "gsc_impressions",
        header: () => (
          <SortHeaderButton
            label="GSC Impr."
            field="gsc_impressions"
            activeField={sortBy}
            activeDir={sortDir}
            align="right"
            onSort={onSortChange}
          />
        ),
        meta: {
          sortField: "gsc_impressions" as IntelligenceSortField,
          align: "right",
        },
        cell: ({ row }) => {
          const item = row.original;
          const derived = deriveChannelMetricStatus({
            value: item.gsc_impressions,
            availabilityState: item.gsc_availability,
            availabilityNote: gscAvailability?.note,
          });
          return (
            <Box ta="right">
              <MetricValue
                value={item.gsc_impressions}
                status={derived.status}
                unit="count"
                metricLabel="GSC Impressions"
                reason={derived.reason}
                onInspectProvenance={onInspectProvenance}
              />
            </Box>
          );
        },
      },
      {
        id: "gsc_ctr",
        header: () => (
          <SortHeaderButton
            label="GSC CTR"
            field="gsc_ctr"
            activeField={sortBy}
            activeDir={sortDir}
            align="right"
            onSort={onSortChange}
          />
        ),
        meta: {
          sortField: "gsc_ctr" as IntelligenceSortField,
          align: "right",
        },
        cell: ({ row }) => {
          const item = row.original;
          const derived = deriveChannelMetricStatus({
            value: item.gsc_ctr,
            availabilityState: item.gsc_availability,
            availabilityNote: gscAvailability?.note,
          });
          return (
            <Box ta="right">
              <MetricValue
                value={item.gsc_ctr}
                status={derived.status}
                unit="ratio"
                metricLabel="GSC CTR"
                reason={derived.reason}
                onInspectProvenance={onInspectProvenance}
              />
            </Box>
          );
        },
      },
      {
        id: "gsc_position",
        header: () => (
          <SortHeaderButton
            label="GSC Pos."
            field="gsc_position"
            activeField={sortBy}
            activeDir={sortDir}
            align="right"
            onSort={onSortChange}
          />
        ),
        meta: {
          sortField: "gsc_position" as IntelligenceSortField,
          align: "right",
        },
        cell: ({ row }) => {
          const item = row.original;
          const derived = deriveChannelMetricStatus({
            value: item.gsc_avg_position,
            availabilityState: item.gsc_availability,
            availabilityNote: gscAvailability?.note,
          });
          return (
            <Box ta="right">
              <MetricValue
                value={item.gsc_avg_position}
                status={derived.status}
                unit="rank"
                metricLabel="GSC Avg Position"
                reason={derived.reason}
                onInspectProvenance={onInspectProvenance}
              />
            </Box>
          );
        },
      },
      {
        id: "ga4_items_viewed",
        header: () => (
          <SortHeaderButton
            label="GA4 Views"
            field="ga4_items_viewed"
            activeField={sortBy}
            activeDir={sortDir}
            align="right"
            onSort={onSortChange}
          />
        ),
        meta: {
          sortField: "ga4_items_viewed" as IntelligenceSortField,
          align: "right",
        },
        cell: ({ row }) => {
          const item = row.original;
          const derived = deriveChannelMetricStatus({
            value: item.ga4_items_viewed,
            availabilityState: item.ga4_availability,
            availabilityNote:
              item.ga4_availability === "observations_unmatched"
                ? `GA4 observations exist for SKU (${item.sku ?? "unknown"}), but attribution is withheld because multiple catalog products share that SKU.`
                : ga4Availability?.note,
          });
          return (
            <Box ta="right">
              <MetricValue
                value={item.ga4_items_viewed}
                status={derived.status}
                unit="count"
                metricLabel="GA4 Items Viewed"
                reason={derived.reason}
                onInspectProvenance={onInspectProvenance}
              />
            </Box>
          );
        },
      },
      {
        id: "ga4_items_added_to_cart",
        header: () => (
          <SortHeaderButton
            label="GA4 Add to Cart"
            field="ga4_items_added_to_cart"
            activeField={sortBy}
            activeDir={sortDir}
            align="right"
            onSort={onSortChange}
          />
        ),
        meta: {
          sortField: "ga4_items_added_to_cart" as IntelligenceSortField,
          align: "right",
        },
        cell: ({ row }) => {
          const item = row.original;
          const atcValue = item.ga4_items_added_to_cart ?? null;
          const derived = deriveChannelMetricStatus({
            value: atcValue,
            availabilityState: item.ga4_availability,
            availabilityNote:
              item.ga4_availability === "observations_unmatched"
                ? `GA4 Add to Cart attribution withheld because multiple catalog products share SKU (${item.sku ?? "unknown"}).`
                : ga4Availability?.note,
          });
          return (
            <Box ta="right">
              <MetricValue
                value={atcValue}
                status={derived.status}
                unit="count"
                metricLabel="GA4 Items Added to Cart"
                reason={derived.reason}
                onInspectProvenance={onInspectProvenance}
              />
            </Box>
          );
        },
      },
      {
        id: "ga4_items_purchased",
        header: () => (
          <SortHeaderButton
            label="GA4 Purch."
            field="ga4_items_purchased"
            activeField={sortBy}
            activeDir={sortDir}
            align="right"
            onSort={onSortChange}
          />
        ),
        meta: {
          sortField: "ga4_items_purchased" as IntelligenceSortField,
          align: "right",
        },
        cell: ({ row }) => {
          const item = row.original;
          const derived = deriveChannelMetricStatus({
            value: item.ga4_items_purchased,
            availabilityState: item.ga4_availability,
            availabilityNote:
              item.ga4_availability === "observations_unmatched"
                ? `GA4 purchase attribution withheld because multiple catalog products share SKU (${item.sku ?? "unknown"}).`
                : ga4Availability?.note,
          });
          return (
            <Box ta="right">
              <MetricValue
                value={item.ga4_items_purchased}
                status={derived.status}
                unit="count"
                metricLabel="GA4 Items Purchased"
                reason={derived.reason}
                onInspectProvenance={onInspectProvenance}
              />
            </Box>
          );
        },
      },
      {
        id: "ga4_item_revenue",
        header: () => (
          <SortHeaderButton
            label="GA4 Item Rev."
            field="ga4_item_revenue"
            activeField={sortBy}
            activeDir={sortDir}
            align="right"
            onSort={onSortChange}
          />
        ),
        meta: {
          sortField: "ga4_item_revenue" as IntelligenceSortField,
          align: "right",
        },
        cell: ({ row }) => {
          const item = row.original;
          const derived = deriveChannelMetricStatus({
            value: item.ga4_item_revenue,
            availabilityState: item.ga4_availability,
            availabilityNote:
              item.ga4_availability === "observations_unmatched"
                ? `GA4 item revenue withheld because multiple catalog products share SKU (${item.sku ?? "unknown"}).`
                : ga4Availability?.note,
            isCurrencyWithheld: ga4CurrencyMismatch,
            currencyNote: ga4CurrencyNote,
          });
          return (
            <Box ta="right">
              <MetricValue
                value={item.ga4_item_revenue}
                status={derived.status}
                unit="currency"
                currency={ga4Currency}
                metricLabel="GA4 Item Revenue"
                reason={derived.reason}
                onInspectProvenance={onInspectProvenance}
              />
            </Box>
          );
        },
      },
      {
        id: "ads_cost",
        header: () => (
          <SortHeaderButton
            label="Ads Spend"
            field="ads_cost"
            activeField={sortBy}
            activeDir={sortDir}
            align="right"
            onSort={onSortChange}
          />
        ),
        meta: {
          sortField: "ads_cost" as IntelligenceSortField,
          align: "right",
        },
        cell: ({ row }) => {
          const item = row.original;
          const derived = deriveChannelMetricStatus({
            value: item.ads_cost,
            availabilityState: item.ads_availability,
            availabilityNote:
              item.ads_availability === "observations_unmatched"
                ? `Google Ads Shopping spend exists for SKU (${item.sku ?? "unknown"}), but attribution is withheld due to duplicate catalog SKU.`
                : adsAvailability?.note,
            isCurrencyWithheld: adsCurrencyMismatch,
            currencyNote: adsCurrencyNote,
          });
          return (
            <Box ta="right">
              <MetricValue
                value={item.ads_cost}
                status={derived.status}
                unit="currency"
                currency={adsCurrency}
                subCentPrecision
                metricLabel="Google Ads Spend"
                reason={derived.reason}
                onInspectProvenance={onInspectProvenance}
              />
            </Box>
          );
        },
      },
      {
        id: "ads_clicks",
        header: () => (
          <SortHeaderButton
            label="Ads Clicks"
            field="ads_clicks"
            activeField={sortBy}
            activeDir={sortDir}
            align="right"
            onSort={onSortChange}
          />
        ),
        meta: {
          sortField: "ads_clicks" as IntelligenceSortField,
          align: "right",
        },
        cell: ({ row }) => {
          const item = row.original;
          const derived = deriveChannelMetricStatus({
            value: item.ads_clicks,
            availabilityState: item.ads_availability,
            availabilityNote:
              item.ads_availability === "observations_unmatched"
                ? `Google Ads clicks withheld due to duplicate SKU (${item.sku ?? "unknown"}).`
                : adsAvailability?.note,
          });
          return (
            <Box ta="right">
              <MetricValue
                value={item.ads_clicks}
                status={derived.status}
                unit="count"
                metricLabel="Google Ads Clicks"
                reason={derived.reason}
                onInspectProvenance={onInspectProvenance}
              />
            </Box>
          );
        },
      },
      {
        id: "ads_cpc",
        header: () => (
          <SortHeaderButton
            label="Ads CPC"
            field="ads_cpc"
            activeField={sortBy}
            activeDir={sortDir}
            align="right"
            onSort={onSortChange}
          />
        ),
        meta: {
          sortField: "ads_cpc" as IntelligenceSortField,
          align: "right",
        },
        cell: ({ row }) => {
          const item = row.original;
          const derived = deriveChannelMetricStatus({
            value: item.ads_cpc,
            availabilityState: item.ads_availability,
            availabilityNote:
              item.ads_availability === "observations_unmatched"
                ? `Google Ads CPC withheld due to duplicate SKU (${item.sku ?? "unknown"}).`
                : adsAvailability?.note,
            isCurrencyWithheld: adsCurrencyMismatch,
            currencyNote: adsCurrencyNote,
          });
          return (
            <Box ta="right">
              <MetricValue
                value={item.ads_cpc}
                status={derived.status}
                unit="currency"
                currency={adsCurrency}
                subCentPrecision
                metricLabel="Google Ads Avg CPC"
                reason={derived.reason}
                onInspectProvenance={onInspectProvenance}
              />
            </Box>
          );
        },
      },
      {
        id: "ads_conversion_value",
        header: () => (
          <SortHeaderButton
            label="Ads Conv. Val."
            field="ads_conversion_value"
            activeField={sortBy}
            activeDir={sortDir}
            align="right"
            onSort={onSortChange}
          />
        ),
        meta: {
          sortField: "ads_conversion_value" as IntelligenceSortField,
          align: "right",
        },
        cell: ({ row }) => {
          const item = row.original;
          const derived = deriveChannelMetricStatus({
            value: item.ads_conversion_value,
            availabilityState: item.ads_availability,
            availabilityNote:
              item.ads_availability === "observations_unmatched"
                ? `Google Ads attributed conversion value withheld due to duplicate SKU (${item.sku ?? "unknown"}).`
                : adsAvailability?.note,
            isCurrencyWithheld: adsCurrencyMismatch,
            currencyNote: adsCurrencyNote,
          });
          return (
            <Box ta="right">
              <MetricValue
                value={item.ads_conversion_value}
                status={derived.status}
                unit="currency"
                currency={adsCurrency}
                subCentPrecision
                metricLabel="Ads Attributed Conv. Value"
                reason={derived.reason}
                onInspectProvenance={onInspectProvenance}
              />
            </Box>
          );
        },
      },
      {
        id: "ads_roas",
        header: () => (
          <SortHeaderButton
            label="Ads ROAS"
            field="ads_roas"
            activeField={sortBy}
            activeDir={sortDir}
            align="right"
            onSort={onSortChange}
          />
        ),
        meta: {
          sortField: "ads_roas" as IntelligenceSortField,
          align: "right",
        },
        cell: ({ row }) => {
          const item = row.original;
          const derived = deriveChannelMetricStatus({
            value: item.ads_roas,
            availabilityState: item.ads_availability,
            availabilityNote:
              item.ads_availability === "observations_unmatched"
                ? `Google Ads ROAS withheld due to duplicate SKU (${item.sku ?? "unknown"}).`
                : adsAvailability?.note,
          });
          return (
            <Box ta="right">
              <MetricValue
                value={item.ads_roas}
                status={derived.status}
                unit="roas"
                metricLabel="Google Ads ROAS"
                reason={derived.reason}
                onInspectProvenance={onInspectProvenance}
              />
            </Box>
          );
        },
      },
    ],
    [
      sortBy,
      sortDir,
      onSortChange,
      buildDetailHref,
      returnTo,
      linkColor,
      gscAvailability?.note,
      ga4Availability?.note,
      priceTaxPresentation.shortLabel,
      priceTaxPresentation.tooltip,
      adsAvailability?.note,
      ga4CurrencyMismatch,
      ga4CurrencyNote,
      ga4Currency,
      adsCurrencyMismatch,
      adsCurrencyNote,
      adsCurrency,
      onInspectProvenance,
      selectedIdSet,
      atMaxCompare,
      onToggleCompareId,
    ],
  );

  const table = useReactTable({
    data: items,
    columns,
    state: { columnVisibility },
    manualSorting: true,
    manualPagination: true,
    getCoreRowModel: getCoreRowModel(),
  });

  return (
    <>
      {/* Desktop & Tablet Data Table */}
      <Box
        visibleFrom="sm"
        tabIndex={0}
        role="region"
        aria-label="Selected store products table"
        style={{ overflowX: "auto" }}
      >
        <Table
          striped
          highlightOnHover
          verticalSpacing="xs"
          horizontalSpacing={5}
        >
          <Table.Thead>
            {table.getHeaderGroups().map((headerGroup) => (
              <Table.Tr key={headerGroup.id}>
                {headerGroup.headers.map((header) => {
                  const meta = header.column.columnDef.meta as
                    | {
                        sortField?: IntelligenceSortField;
                        align?: "left" | "right";
                      }
                    | undefined;
                  const ariaSort = meta?.sortField
                    ? sortBy === meta.sortField
                      ? sortDir === "asc"
                        ? "ascending"
                        : "descending"
                      : "none"
                    : undefined;

                  return (
                    <Table.Th
                      key={header.id}
                      aria-sort={ariaSort}
                      style={{
                        textAlign: meta?.align ?? "left",
                        whiteSpace: "nowrap",
                      }}
                    >
                      {header.isPlaceholder
                        ? null
                        : flexRender(
                            header.column.columnDef.header,
                            header.getContext(),
                          )}
                    </Table.Th>
                  );
                })}
              </Table.Tr>
            ))}
          </Table.Thead>
          <Table.Tbody>
            {table.getRowModel().rows.map((row) => (
              <Table.Tr key={row.id}>
                {row.getVisibleCells().map((cell) => (
                  <Table.Td key={cell.id}>
                    {flexRender(cell.column.columnDef.cell, cell.getContext())}
                  </Table.Td>
                ))}
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Box>

      {/* Mobile Lookup-Optimized Cards (< 768px) */}
      <Stack gap="xs" hiddenFrom="sm" aria-label="Selected store products list">
        {items.map((item) => {
          const decodedTitle = decodeHtmlEntities(item.canonical_title);
          const detailHref = buildDetailHref(item.canonical_product_id);
          const gscDerived = deriveChannelMetricStatus({
            value: item.gsc_clicks,
            availabilityState: item.gsc_availability,
            availabilityNote: gscAvailability?.note,
          });
          const ga4Derived = deriveChannelMetricStatus({
            value: item.ga4_item_revenue,
            availabilityState: item.ga4_availability,
            availabilityNote:
              item.ga4_availability === "observations_unmatched"
                ? `GA4 observations withheld due to duplicate SKU (${item.sku ?? "unknown"}).`
                : ga4Availability?.note,
            isCurrencyWithheld: ga4CurrencyMismatch,
            currencyNote: ga4CurrencyNote,
          });
          const adsDerived = deriveChannelMetricStatus({
            value: item.ads_cost,
            availabilityState: item.ads_availability,
            availabilityNote:
              item.ads_availability === "observations_unmatched"
                ? `Google Ads observations withheld due to duplicate SKU (${item.sku ?? "unknown"}).`
                : adsAvailability?.note,
            isCurrencyWithheld: adsCurrencyMismatch,
            currencyNote: adsCurrencyNote,
          });

          return (
            <Paper key={item.source_product_id} withBorder p="xs">
              <Stack gap={6}>
                <Group
                  justify="space-between"
                  align="flex-start"
                  wrap="nowrap"
                  gap="xs"
                >
                  <Group
                    gap="xs"
                    wrap="nowrap"
                    align="flex-start"
                    style={{ minWidth: 0, flex: 1 }}
                  >
                    <ProductThumbnail
                      src={item.primary_thumbnail_url}
                      size={44}
                      decorative
                      testId={`product-mobile-thumb-${item.source_product_id}`}
                    />
                    <Stack gap={2} style={{ minWidth: 0 }}>
                      <Anchor
                        component={Link}
                        to={detailHref}
                        state={{ returnTo, returnLabel: "Products" }}
                        size="sm"
                        fw={600}
                        style={{ color: linkColor, lineHeight: 1.25 }}
                      >
                        {decodedTitle}
                      </Anchor>
                      <Text size="xs" ff="monospace" c="dimmed">
                        {item.sku ?? "NO-SKU"} · #{item.external_id}
                      </Text>
                    </Stack>
                  </Group>
                  <Stack gap={1} align="flex-end" style={{ flexShrink: 0 }}>
                    <Text
                      size="xs"
                      fw={700}
                      className="pip-tabular"
                      style={{ whiteSpace: "nowrap" }}
                    >
                      {formatAnalyticalValue(
                        item.price_amount,
                        "currency",
                        item.currency,
                      )}
                    </Text>
                    <Tooltip
                      label={priceTaxPresentation.tooltip}
                      multiline
                      maw={280}
                      withArrow
                    >
                      <Text
                        size="10px"
                        c="dimmed"
                        style={{ whiteSpace: "nowrap" }}
                      >
                        {priceTaxPresentation.shortLabel}
                      </Text>
                    </Tooltip>
                  </Stack>
                </Group>

                <Group gap={6} wrap="wrap">
                  <SemanticPill tone={getStockStatusTone(item.stock_status)}>
                    {formatStockStatusLabel(
                      item.stock_status,
                      item.stock_quantity,
                    )}
                  </SemanticPill>
                  {item.category_name && (
                    <Text size="xs" c="dimmed">
                      {decodeHtmlEntities(item.category_name)}
                    </Text>
                  )}
                </Group>

                {(hasGsc || hasGa4 || hasAds) && (
                  <Group gap="md" wrap="wrap">
                    {hasGsc && (
                      <Group gap={4}>
                        <Text size="xs" c="dimmed">
                          GSC:
                        </Text>
                        <MetricValue
                          value={item.gsc_clicks}
                          status={gscDerived.status}
                          unit="count"
                          metricLabel="GSC Clicks"
                          reason={gscDerived.reason}
                          onInspectProvenance={onInspectProvenance}
                        />
                      </Group>
                    )}
                    {hasGa4 && (
                      <Group gap={4}>
                        <Text size="xs" c="dimmed">
                          GA4 Rev:
                        </Text>
                        <MetricValue
                          value={item.ga4_item_revenue}
                          status={ga4Derived.status}
                          unit="currency"
                          currency={ga4Currency}
                          metricLabel="GA4 Item Revenue"
                          reason={ga4Derived.reason}
                          onInspectProvenance={onInspectProvenance}
                        />
                      </Group>
                    )}
                    {hasAds && (
                      <Group gap={4}>
                        <Text size="xs" c="dimmed">
                          Ads:
                        </Text>
                        <MetricValue
                          value={item.ads_cost}
                          status={adsDerived.status}
                          unit="currency"
                          currency={adsCurrency}
                          subCentPrecision
                          metricLabel="Google Ads Spend"
                          reason={adsDerived.reason}
                          onInspectProvenance={onInspectProvenance}
                        />
                      </Group>
                    )}
                  </Group>
                )}

                <Group
                  justify="space-between"
                  align="center"
                  wrap="wrap"
                  gap="xs"
                >
                  <Checkbox
                    size="xs"
                    label="Compare"
                    checked={selectedIdSet.has(item.canonical_product_id)}
                    disabled={
                      !selectedIdSet.has(item.canonical_product_id) &&
                      atMaxCompare
                    }
                    onChange={() => onToggleCompareId(item)}
                    aria-label={
                      selectedIdSet.has(item.canonical_product_id)
                        ? `Deselect ${decodedTitle} from comparison`
                        : `Select ${decodedTitle} for comparison`
                    }
                  />
                  <Button
                    component={Link}
                    to={detailHref}
                    state={{ returnTo, returnLabel: "Products" }}
                    size="compact-xs"
                    variant="default"
                    rightSection={<ExternalLink size={12} />}
                  >
                    Inspect Product
                  </Button>
                </Group>
              </Stack>
            </Paper>
          );
        })}
      </Stack>
    </>
  );
}
