import {
  ActionIcon,
  Anchor,
  Box,
  Button,
  Group,
  Paper,
  Stack,
  Table,
  Text,
  Title,
  Tooltip,
  useComputedColorScheme,
} from "@mantine/core";
import { Package, Plus, X } from "lucide-react";
import { Suspense, lazy, useState } from "react";
import { Link } from "react-router";
import type {
  MetricRegistryEntry,
  ProductComparisonResponse,
  UnifiedProductListItem,
} from "../../api/intelligence";
import { decodeHtmlEntities } from "../../domain/analyticalFormat";
import {
  METRIC_SOURCE_GROUP_META,
  evaluateComparisonSliceMetric,
  formatComparisonDeltaCell,
  formatMetricRowUnitLabel,
  resolveMetricCurrency,
} from "../../domain/comparisonPresentation";
import type { TranslatedApiError } from "../../query/errorTranslation";
import { MAX_COMPARE_PRODUCTS } from "../../routing/urlState";
import { AnalyticalState } from "../analytical/AnalyticalState";
import {
  type MetricProvenancePayload,
  MetricValue,
} from "../analytical/MetricValue";
import { SemanticPill } from "../analytical/SemanticPill";
import { ProductThumbnail } from "../products/ProductThumbnail";
import type { PriceTaxBasis } from "../../domain/priceTaxBasis";
import { CompareProductPicker } from "./CompareProductPicker";

const LazyCompareVisualCharts = lazy(() => import("./CompareVisualCharts"));

export interface ProductComparisonPanelProps {
  sourceCode: string;
  storeName: string;
  dateFrom: string;
  dateTo: string;
  selectedIds: number[];
  data: ProductComparisonResponse | undefined;
  visibleDefinitions: MetricRegistryEntry[];
  isLoading: boolean;
  error: TranslatedApiError | null;
  productsBrowseHref: string;
  buildDetailHref: (canonicalId: number) => string;
  returnTo: string;
  onAddProduct: (item: UnifiedProductListItem) => void;
  onRemoveId: (canonicalId: number) => void;
  onClearAll: () => void;
  onRetry: () => void;
  onInspectProvenance: (payload: MetricProvenancePayload) => void;
  priceTaxBasis?: PriceTaxBasis | null;
}

export function ProductComparisonPanel({
  sourceCode,
  storeName,
  dateFrom,
  dateTo,
  selectedIds,
  data,
  visibleDefinitions,
  isLoading,
  error,
  productsBrowseHref,
  buildDetailHref,
  returnTo,
  onAddProduct,
  onRemoveId,
  onClearAll,
  onRetry,
  onInspectProvenance,
  priceTaxBasis,
}: ProductComparisonPanelProps) {
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";
  const linkColor = dark ? "#93c5fd" : "#1d4ed8";
  const stickyBg = dark ? "#1a1b1e" : "#ffffff";
  const [pickerOpen, setPickerOpen] = useState(false);

  // 0 selected: Clean cold start (zero silent product substitution)
  if (selectedIds.length === 0) {
    return (
      <Stack gap="md">
        <AnalyticalState
          kind="empty"
          title="Select 2 to 5 same-store products to compare"
          description={`Start by adding products from ${storeName} below, or return to the Products explorer to select items using the row checkboxes.`}
        />
        <Group>
          <Button
            component={Link}
            to={productsBrowseHref}
            size="xs"
            variant="default"
            leftSection={<Package size={14} />}
          >
            Browse Products to Select
          </Button>
        </Group>
        <CompareProductPicker
          mode="multi"
          sourceCode={sourceCode}
          storeName={storeName}
          dateFrom={dateFrom}
          dateTo={dateTo}
          selectedIds={selectedIds}
          onSelect={onAddProduct}
        />
      </Stack>
    );
  }

  // 1 selected: Preserve explicit first selection and let user add 1-4 peers immediately
  if (selectedIds.length === 1) {
    const firstId = selectedIds[0];
    return (
      <Stack gap="md">
        <Paper withBorder p="md">
          <Stack gap="xs">
            <Group justify="space-between" wrap="wrap" gap="xs">
              <Group gap="xs" wrap="wrap">
                <Title order={3} size="h4">
                  1 product selected — add at least 1 more to compare
                </Title>
                <SemanticPill tone="accent">Product #{firstId}</SemanticPill>
              </Group>
              <Group gap="xs">
                <Button size="xs" variant="subtle" onClick={onClearAll}>
                  Clear selection
                </Button>
                <Button
                  component={Link}
                  to={productsBrowseHref}
                  size="xs"
                  variant="default"
                  leftSection={<Package size={14} />}
                >
                  Browse Products
                </Button>
              </Group>
            </Group>
            <Text size="xs" c="dimmed">
              Product comparison requires between 2 and {MAX_COMPARE_PRODUCTS}{" "}
              explicitly chosen products from <strong>{storeName}</strong>.
              Search below to add another eligible product without leaving this
              page.
            </Text>
          </Stack>
        </Paper>

        <CompareProductPicker
          mode="multi"
          sourceCode={sourceCode}
          storeName={storeName}
          dateFrom={dateFrom}
          dateTo={dateTo}
          selectedIds={selectedIds}
          onSelect={onAddProduct}
          title={`Add a 2nd–${MAX_COMPARE_PRODUCTS}th product from ${storeName}`}
        />
      </Stack>
    );
  }

  if (error) {
    return (
      <Stack gap="md">
        <AnalyticalState
          kind={
            error.kind === "unauthorized" || error.kind === "forbidden"
              ? "unauthorized"
              : "error"
          }
          title="Unable to compute product comparison"
          error={error}
          actionLabel="Retry comparison"
          onAction={onRetry}
        />
        <Group gap="xs">
          <Button size="xs" variant="subtle" onClick={onClearAll}>
            Clear invalid selection
          </Button>
          <Button
            component={Link}
            to={productsBrowseHref}
            size="xs"
            variant="default"
          >
            Return to Products
          </Button>
        </Group>
      </Stack>
    );
  }

  if (isLoading || !data) {
    return (
      <AnalyticalState
        kind="loading"
        title={`Comparing ${selectedIds.length} products in ${storeName}…`}
        description="Computing aligned commercial snapshot and multi-channel metrics for your reporting window."
      />
    );
  }

  const baselineProduct = data.products[0];
  const catalogCurrency = baselineProduct?.currency ?? "EUR";

  return (
    <Stack gap="md">
      {/* Selected Subject Pills & Quick Add/Clear Bar */}
      <Paper withBorder p="sm">
        <Stack gap="xs">
          <Group justify="space-between" align="center" wrap="wrap" gap="xs">
            <Group gap="xs" wrap="wrap" align="center">
              <Text size="xs" fw={700}>
                Comparing {data.products.length} products in {storeName}:
              </Text>
              {data.products.map((p, idx) => (
                <Group
                  key={p.canonical_product_id}
                  gap={4}
                  px={8}
                  py={2}
                  style={{
                    borderRadius: 4,
                    border: "1px solid var(--mantine-color-default-border)",
                  }}
                >
                  <Text size="xs" fw={600}>
                    {idx === 0 ? "Baseline · " : ""}
                    {p.sku ?? `#${p.external_id}`}
                  </Text>
                  <ActionIcon
                    size="xs"
                    variant="subtle"
                    aria-label={`Remove ${decodeHtmlEntities(p.canonical_title)} from comparison`}
                    onClick={() => onRemoveId(p.canonical_product_id)}
                  >
                    <X size={12} />
                  </ActionIcon>
                </Group>
              ))}
            </Group>
            <Group gap="xs" wrap="nowrap">
              {data.products.length < MAX_COMPARE_PRODUCTS && (
                <Button
                  size="compact-xs"
                  variant="default"
                  leftSection={<Plus size={12} />}
                  aria-expanded={pickerOpen}
                  onClick={() => setPickerOpen((v) => !v)}
                >
                  {pickerOpen
                    ? "Hide picker"
                    : `Add product (${data.products.length}/${MAX_COMPARE_PRODUCTS})`}
                </Button>
              )}
              <Button size="compact-xs" variant="subtle" onClick={onClearAll}>
                Clear all
              </Button>
            </Group>
          </Group>

          {pickerOpen && data.products.length < MAX_COMPARE_PRODUCTS && (
            <CompareProductPicker
              mode="multi"
              sourceCode={sourceCode}
              storeName={storeName}
              dateFrom={dateFrom}
              dateTo={dateTo}
              selectedIds={selectedIds}
              onSelect={onAddProduct}
              title={`Add another product (up to ${MAX_COMPARE_PRODUCTS})`}
            />
          )}
        </Stack>
      </Paper>

      {/* Desktop Side-by-Side Comparison Matrix */}
      <Paper withBorder p="sm" visibleFrom="sm">
        <Box
          tabIndex={0}
          role="region"
          aria-label="Product comparison matrix"
          style={{ overflowX: "auto" }}
        >
          <Table striped verticalSpacing="xs" horizontalSpacing="sm">
            <Table.Thead>
              <Table.Tr>
                <Table.Th
                  style={{
                    position: "sticky",
                    left: 0,
                    zIndex: 2,
                    backgroundColor: stickyBg,
                    minWidth: 210,
                  }}
                >
                  <Text size="xs" fw={700}>
                    Metric
                  </Text>
                </Table.Th>
                {data.products.map((product, index) => {
                  const decodedTitle = decodeHtmlEntities(
                    product.canonical_title,
                  );
                  return (
                    <Table.Th
                      key={product.canonical_product_id}
                      style={{ minWidth: 195, verticalAlign: "top" }}
                    >
                      <Stack gap={6}>
                        <Group
                          justify="space-between"
                          align="flex-start"
                          wrap="nowrap"
                          gap={4}
                        >
                          <ProductThumbnail
                            src={product.primary_thumbnail_url}
                            size={64}
                            decorative
                            testId={`compare-col-thumb-${product.canonical_product_id}`}
                          />
                          <ActionIcon
                            size="xs"
                            variant="subtle"
                            aria-label={`Remove ${decodedTitle} column`}
                            onClick={() =>
                              onRemoveId(product.canonical_product_id)
                            }
                          >
                            <X size={12} />
                          </ActionIcon>
                        </Group>
                        <Stack gap={2}>
                          <Anchor
                            component={Link}
                            to={buildDetailHref(product.canonical_product_id)}
                            state={{
                              returnTo,
                              returnLabel: "Product Comparison",
                            }}
                            size="xs"
                            fw={700}
                            style={{ color: linkColor, lineHeight: 1.25 }}
                          >
                            {decodedTitle}
                          </Anchor>
                          <Group gap={4} wrap="wrap">
                            <Text size="xs" ff="monospace" c="dimmed">
                              {product.sku ?? "NO-SKU"} · #{product.external_id}
                            </Text>
                            {index === 0 && (
                              <SemanticPill tone="accent">
                                Baseline
                              </SemanticPill>
                            )}
                          </Group>
                          <Text size="xs" c="dimmed">
                            {product.source_code}
                            {product.scope_kind === "source_product"
                              ? " · Member scope"
                              : ""}
                          </Text>
                        </Stack>
                      </Stack>
                    </Table.Th>
                  );
                })}
              </Table.Tr>
            </Table.Thead>

            <Table.Tbody>
              {visibleDefinitions.map((def) => {
                const metricCurrency = resolveMetricCurrency(
                  def,
                  catalogCurrency,
                  data.quality,
                );
                const rowUnit = formatMetricRowUnitLabel(
                  def,
                  metricCurrency,
                  priceTaxBasis,
                );
                const groupMeta = METRIC_SOURCE_GROUP_META[def.source_system];

                return (
                  <Table.Tr key={def.metric_id}>
                    <Table.Td
                      style={{
                        position: "sticky",
                        left: 0,
                        zIndex: 1,
                        backgroundColor: stickyBg,
                      }}
                    >
                      <Stack gap={2}>
                        <Tooltip label={def.notes} multiline w={260}>
                          <Text size="xs" fw={600} style={{ cursor: "help" }}>
                            {def.display_name}
                          </Text>
                        </Tooltip>
                        <Group gap={6} wrap="wrap">
                          <Text size="xs" c="dimmed">
                            {groupMeta.short}
                          </Text>
                          <Text size="xs" c="dimmed" className="pip-tabular">
                            · {rowUnit}
                          </Text>
                        </Group>
                      </Stack>
                    </Table.Td>

                    {data.products.map((product, index) => {
                      const evaluated = evaluateComparisonSliceMetric({
                        def,
                        slice: product.current,
                        catalogCurrency: product.currency,
                        quality: data.quality,
                      });
                      const refDelta =
                        index > 0
                          ? product.reference_deltas.find(
                              (d) => d.metric_id === def.metric_id,
                            )
                          : undefined;
                      const formattedDelta =
                        index > 0
                          ? formatComparisonDeltaCell(
                              refDelta,
                              def,
                              metricCurrency,
                            )
                          : null;

                      return (
                        <Table.Td
                          key={`${def.metric_id}-${product.canonical_product_id}`}
                          ta="right"
                          style={{ verticalAlign: "top" }}
                        >
                          <Stack gap={2} align="flex-end">
                            <MetricValue
                              value={evaluated.displayValue}
                              status={evaluated.status}
                              unit={evaluated.unit}
                              currency={evaluated.currency}
                              subCentPrecision={evaluated.subCentPrecision}
                              metricLabel={`${def.display_name} (${product.sku ?? `#${product.external_id}`})`}
                              reason={evaluated.reason}
                              onInspectProvenance={onInspectProvenance}
                            />
                            {formattedDelta &&
                              (formattedDelta.comparable ? (
                                formattedDelta.text !== "—" && (
                                  <Text
                                    size="xs"
                                    c="dimmed"
                                    className="pip-tabular"
                                    style={{ whiteSpace: "nowrap" }}
                                  >
                                    vs base: {formattedDelta.text}
                                  </Text>
                                )
                              ) : (
                                <Tooltip
                                  label={
                                    formattedDelta.reason ??
                                    "Not comparable against baseline"
                                  }
                                  multiline
                                  w={240}
                                >
                                  <span>
                                    <SemanticPill tone="neutral">
                                      ≠ Not comparable
                                    </SemanticPill>
                                  </span>
                                </Tooltip>
                              ))}
                          </Stack>
                        </Table.Td>
                      );
                    })}
                  </Table.Tr>
                );
              })}
            </Table.Tbody>
          </Table>
        </Box>
      </Paper>

      {/* Mobile Stacked Metric Cards (390px, 0px overflow) */}
      <Stack
        gap="xs"
        hiddenFrom="sm"
        aria-label="Mobile product comparison cards"
      >
        {visibleDefinitions.map((def) => {
          const metricCurrency = resolveMetricCurrency(
            def,
            catalogCurrency,
            data.quality,
          );
          const rowUnit = formatMetricRowUnitLabel(
            def,
            metricCurrency,
            priceTaxBasis,
          );
          return (
            <Paper key={def.metric_id} withBorder p="xs">
              <Stack gap={6}>
                <Group justify="space-between" wrap="wrap" gap={4}>
                  <Text size="xs" fw={700}>
                    {def.display_name}
                  </Text>
                  <Text size="xs" c="dimmed">
                    {rowUnit}
                  </Text>
                </Group>
                {data.products.map((product, index) => {
                  const evaluated = evaluateComparisonSliceMetric({
                    def,
                    slice: product.current,
                    catalogCurrency: product.currency,
                    quality: data.quality,
                  });
                  const refDelta =
                    index > 0
                      ? product.reference_deltas.find(
                          (d) => d.metric_id === def.metric_id,
                        )
                      : undefined;
                  const formattedDelta =
                    index > 0
                      ? formatComparisonDeltaCell(refDelta, def, metricCurrency)
                      : null;

                  return (
                    <Group
                      key={`${def.metric_id}-mob-${product.canonical_product_id}`}
                      justify="space-between"
                      align="center"
                      wrap="wrap"
                      gap={4}
                    >
                      <Text size="xs" c="dimmed">
                        {index === 0 ? "Base · " : ""}
                        {product.sku ?? `#${product.external_id}`}
                      </Text>
                      <Group gap={6} wrap="nowrap">
                        <MetricValue
                          value={evaluated.displayValue}
                          status={evaluated.status}
                          unit={evaluated.unit}
                          currency={evaluated.currency}
                          subCentPrecision={evaluated.subCentPrecision}
                          metricLabel={def.display_name}
                          reason={evaluated.reason}
                          onInspectProvenance={onInspectProvenance}
                        />
                        {formattedDelta?.comparable &&
                          formattedDelta.text !== "—" && (
                            <Text size="xs" c="dimmed" className="pip-tabular">
                              ({formattedDelta.text})
                            </Text>
                          )}
                      </Group>
                    </Group>
                  );
                })}
              </Stack>
            </Paper>
          );
        })}
      </Stack>

      {/* Lazy-Loaded Visual Bar Comparison */}
      <Suspense
        fallback={
          <AnalyticalState
            kind="loading"
            title="Loading comparison chart…"
            description="Preparing visual metric comparison and data table."
          />
        }
      >
        <LazyCompareVisualCharts
          kind="products"
          products={data.products}
          definitions={visibleDefinitions}
          quality={data.quality}
        />
      </Suspense>
    </Stack>
  );
}
