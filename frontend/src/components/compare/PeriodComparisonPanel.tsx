import {
  Anchor,
  Box,
  Button,
  Group,
  Paper,
  Stack,
  Table,
  Text,
  Tooltip,
  useComputedColorScheme,
} from "@mantine/core";
import { CalendarRange, Package } from "lucide-react";
import { Suspense, lazy, useState } from "react";
import { Link } from "react-router";
import type {
  MetricRegistryEntry,
  PeriodComparisonResponse,
  UnifiedProductDetail,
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
import { MAX_COMPARISON_WINDOW_DAYS } from "../../routing/urlState";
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

export interface PeriodComparisonPanelProps {
  sourceCode: string;
  storeName: string;
  dateFrom: string;
  dateTo: string;
  targetId: number | null;
  targetDetail?: UnifiedProductDetail | undefined;
  data: PeriodComparisonResponse | undefined;
  visibleDefinitions: MetricRegistryEntry[];
  isLoading: boolean;
  error: TranslatedApiError | null;
  productsBrowseHref: string;
  buildDetailHref: (canonicalId: number) => string;
  returnTo: string;
  onSelectTarget: (item: UnifiedProductListItem) => void;
  onClearTarget: () => void;
  onRetry: () => void;
  onInspectProvenance: (payload: MetricProvenancePayload) => void;
  priceTaxBasis?: PriceTaxBasis | null;
}

export function PeriodComparisonPanel({
  sourceCode,
  storeName,
  dateFrom,
  dateTo,
  targetId,
  targetDetail,
  data,
  visibleDefinitions,
  isLoading,
  error,
  productsBrowseHref,
  buildDetailHref,
  returnTo,
  onSelectTarget,
  onClearTarget,
  onRetry,
  onInspectProvenance,
  priceTaxBasis,
}: PeriodComparisonPanelProps) {
  const [showPicker, setShowPicker] = useState(false);
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";
  const linkColor = dark ? "#93c5fd" : "#1d4ed8";

  if (!targetId) {
    return (
      <Stack gap="md">
        <AnalyticalState
          kind="empty"
          title="Select a product to compare across equal reporting periods"
          description={`Choose a target product in ${storeName} below, or launch Period Comparison directly from any Product Detail view. Equal-duration periods up to ${MAX_COMPARISON_WINDOW_DAYS} days are supported.`}
        />
        <Group>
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
        <CompareProductPicker
          mode="single"
          sourceCode={sourceCode}
          storeName={storeName}
          dateFrom={dateFrom}
          dateTo={dateTo}
          selectedIds={[]}
          onSelect={onSelectTarget}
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
          title="Unable to compute reporting-period comparison"
          error={error}
          actionLabel="Retry period comparison"
          onAction={onRetry}
        />
        <Group gap="xs">
          <Button size="xs" variant="subtle" onClick={onClearTarget}>
            Choose a different product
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
        title={`Comparing reporting periods for product #${targetId}…`}
        description="Computing equal-duration current vs prior window observations and coverage."
      />
    );
  }

  const entry = data.products[0];
  if (!entry) {
    return (
      <AnalyticalState
        kind="empty"
        title="Target product not returned in period comparison"
        description="Select another authorized product in this store."
        actionLabel="Choose another product"
        onAction={onClearTarget}
      />
    );
  }

  const decodedTitle = decodeHtmlEntities(entry.canonical_title);

  return (
    <Stack gap="md">
      {/* Target Subject & Equal-Duration Period Boundaries Header */}
      <Paper withBorder p="md">
        <Stack gap="xs">
          <Group
            justify="space-between"
            align="flex-start"
            wrap="wrap"
            gap="xs"
          >
            <Group gap="sm" wrap="nowrap" align="flex-start">
              <ProductThumbnail
                src={
                  targetDetail?.selected_member.primary_thumbnail_url ?? null
                }
                size={44}
                decorative
                testId={`period-target-thumb-${entry.canonical_product_id}`}
              />
              <Stack gap={2}>
                <Group gap="xs" wrap="wrap">
                  <Anchor
                    component={Link}
                    to={buildDetailHref(entry.canonical_product_id)}
                    state={{ returnTo, returnLabel: "Period Comparison" }}
                    size="sm"
                    fw={700}
                    style={{ color: linkColor }}
                  >
                    {decodedTitle}
                  </Anchor>
                  <SemanticPill tone="accent">
                    {data.period_days}-day equal-duration comparison (max{" "}
                    {MAX_COMPARISON_WINDOW_DAYS}d)
                  </SemanticPill>
                </Group>
                <Text size="xs" ff="monospace" c="dimmed">
                  {entry.sku ?? "NO-SKU"} · #{entry.external_id} ·{" "}
                  {entry.source_code}
                  {entry.scope_kind === "source_product"
                    ? " · Single member scope"
                    : " · Canonical scope"}
                </Text>
              </Stack>
            </Group>

            <Button
              size="compact-xs"
              variant="default"
              onClick={() => setShowPicker((v) => !v)}
            >
              {showPicker ? "Hide target picker" : "Change target"}
            </Button>
          </Group>

          <Group gap="md" wrap="wrap">
            <Group gap={6}>
              <CalendarRange size={14} aria-hidden="true" />
              <Text size="xs" className="pip-tabular">
                <strong>Current Period:</strong> {data.current_date_from} →{" "}
                {data.current_date_to}
              </Text>
            </Group>
            <Text size="xs" className="pip-tabular" c="dimmed">
              <strong>Previous Period:</strong> {data.previous_date_from} →{" "}
              {data.previous_date_to}
            </Text>
          </Group>

          {showPicker && (
            <CompareProductPicker
              mode="single"
              sourceCode={sourceCode}
              storeName={storeName}
              dateFrom={dateFrom}
              dateTo={dateTo}
              selectedIds={[entry.canonical_product_id]}
              onSelect={(item) => {
                setShowPicker(false);
                onSelectTarget(item);
              }}
            />
          )}
        </Stack>
      </Paper>

      {/* Desktop Period Comparison Table */}
      <Paper withBorder p="sm" visibleFrom="sm">
        <Box
          tabIndex={0}
          role="region"
          aria-label="Reporting period comparison table"
          style={{ overflowX: "auto" }}
        >
          <Table striped verticalSpacing="xs" horizontalSpacing="sm">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Metric</Table.Th>
                <Table.Th ta="right">
                  Previous ({data.previous_date_from} → {data.previous_date_to})
                </Table.Th>
                <Table.Th ta="right">
                  Current ({data.current_date_from} → {data.current_date_to})
                </Table.Th>
                <Table.Th ta="right">Change / Comparability</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {visibleDefinitions.map((def) => {
                const metricCurrency = resolveMetricCurrency(
                  def,
                  entry.currency,
                  data.current_quality,
                );
                const rowUnit = formatMetricRowUnitLabel(
                  def,
                  metricCurrency,
                  priceTaxBasis,
                );
                const groupMeta = METRIC_SOURCE_GROUP_META[def.source_system];

                const prevCell = evaluateComparisonSliceMetric({
                  def,
                  slice: entry.previous,
                  catalogCurrency: entry.currency,
                  quality: data.previous_quality,
                });
                const curCell = evaluateComparisonSliceMetric({
                  def,
                  slice: entry.current,
                  catalogCurrency: entry.currency,
                  quality: data.current_quality,
                });
                const delta = entry.deltas.find(
                  (d) => d.metric_id === def.metric_id,
                );
                const eitherPeriodWithheld =
                  prevCell.status === "withheld" ||
                  curCell.status === "withheld" ||
                  prevCell.status === "ambiguous_identity" ||
                  curCell.status === "ambiguous_identity";
                const rawFormatted = formatComparisonDeltaCell(
                  delta,
                  def,
                  metricCurrency,
                );
                const formatted = eitherPeriodWithheld
                  ? {
                      comparable: false,
                      text: "Not comparable",
                      tone: "neutral" as const,
                      reason:
                        prevCell.status === "withheld" ||
                        prevCell.status === "ambiguous_identity"
                          ? (prevCell.reason ??
                            "Previous period metric withheld; delta cannot be computed.")
                          : (curCell.reason ??
                            "Current period metric withheld; delta cannot be computed."),
                    }
                  : rawFormatted;

                return (
                  <Table.Tr key={def.metric_id}>
                    <Table.Td>
                      <Stack gap={2}>
                        <Tooltip label={def.notes} multiline w={260}>
                          <Text size="xs" fw={600} style={{ cursor: "help" }}>
                            {def.display_name}
                          </Text>
                        </Tooltip>
                        <Text size="xs" c="dimmed">
                          {groupMeta.short} · {rowUnit}
                        </Text>
                      </Stack>
                    </Table.Td>
                    <Table.Td ta="right">
                      <MetricValue
                        value={prevCell.displayValue}
                        status={prevCell.status}
                        unit={prevCell.unit}
                        currency={prevCell.currency}
                        subCentPrecision={prevCell.subCentPrecision}
                        metricLabel={`Previous ${def.display_name}`}
                        reason={prevCell.reason}
                        onInspectProvenance={onInspectProvenance}
                      />
                    </Table.Td>
                    <Table.Td ta="right">
                      <MetricValue
                        value={curCell.displayValue}
                        status={curCell.status}
                        unit={curCell.unit}
                        currency={curCell.currency}
                        subCentPrecision={curCell.subCentPrecision}
                        metricLabel={`Current ${def.display_name}`}
                        reason={curCell.reason}
                        onInspectProvenance={onInspectProvenance}
                      />
                    </Table.Td>
                    <Table.Td ta="right">
                      {!formatted.comparable ? (
                        <MetricValue
                          value={null}
                          status="incompatible"
                          unit="raw"
                          metricLabel={`${def.display_name} Period Delta`}
                          reason={formatted.reason}
                          onInspectProvenance={onInspectProvenance}
                        />
                      ) : formatted.text === "—" ? (
                        <Text size="xs" c="dimmed">
                          —
                        </Text>
                      ) : (
                        <SemanticPill tone={formatted.tone}>
                          {formatted.text}
                        </SemanticPill>
                      )}
                    </Table.Td>
                  </Table.Tr>
                );
              })}
            </Table.Tbody>
          </Table>
        </Box>
      </Paper>

      {/* Mobile Period Comparison Cards */}
      <Stack
        gap="xs"
        hiddenFrom="sm"
        aria-label="Mobile period comparison cards"
      >
        {visibleDefinitions.map((def) => {
          const metricCurrency = resolveMetricCurrency(
            def,
            entry.currency,
            data.current_quality,
          );
          const prevCell = evaluateComparisonSliceMetric({
            def,
            slice: entry.previous,
            catalogCurrency: entry.currency,
            quality: data.previous_quality,
          });
          const curCell = evaluateComparisonSliceMetric({
            def,
            slice: entry.current,
            catalogCurrency: entry.currency,
            quality: data.current_quality,
          });
          const delta = entry.deltas.find((d) => d.metric_id === def.metric_id);
          const eitherPeriodWithheld =
            prevCell.status === "withheld" ||
            curCell.status === "withheld" ||
            prevCell.status === "ambiguous_identity" ||
            curCell.status === "ambiguous_identity";
          const rawFormatted = formatComparisonDeltaCell(
            delta,
            def,
            metricCurrency,
          );
          const formatted = eitherPeriodWithheld
            ? {
                comparable: false,
                text: "Not comparable",
                tone: "neutral" as const,
                reason:
                  prevCell.status === "withheld" ||
                  prevCell.status === "ambiguous_identity"
                    ? (prevCell.reason ??
                      "Previous period metric withheld; delta cannot be computed.")
                    : (curCell.reason ??
                      "Current period metric withheld; delta cannot be computed."),
              }
            : rawFormatted;

          return (
            <Paper key={def.metric_id} withBorder p="xs">
              <Stack gap={4}>
                <Group justify="space-between" gap="xs">
                  <Text size="xs" fw={700}>
                    {def.display_name}
                  </Text>
                  {!formatted.comparable ? (
                    <MetricValue
                      value={null}
                      status="incompatible"
                      unit="raw"
                      metricLabel={`${def.display_name} Period Delta`}
                      reason={formatted.reason}
                      onInspectProvenance={onInspectProvenance}
                    />
                  ) : (
                    <SemanticPill tone={formatted.tone}>
                      {formatted.text}
                    </SemanticPill>
                  )}
                </Group>
                <Group justify="space-between">
                  <Text size="xs" c="dimmed">
                    Previous:
                  </Text>
                  <MetricValue
                    value={prevCell.displayValue}
                    status={prevCell.status}
                    unit={prevCell.unit}
                    currency={prevCell.currency}
                    subCentPrecision={prevCell.subCentPrecision}
                    metricLabel={`Previous ${def.display_name}`}
                    reason={prevCell.reason}
                    onInspectProvenance={onInspectProvenance}
                  />
                </Group>
                <Group justify="space-between">
                  <Text size="xs" c="dimmed">
                    Current:
                  </Text>
                  <MetricValue
                    value={curCell.displayValue}
                    status={curCell.status}
                    unit={curCell.unit}
                    currency={curCell.currency}
                    subCentPrecision={curCell.subCentPrecision}
                    metricLabel={`Current ${def.display_name}`}
                    reason={curCell.reason}
                    onInspectProvenance={onInspectProvenance}
                  />
                </Group>
              </Stack>
            </Paper>
          );
        })}
      </Stack>

      {/* Lazy-Loaded Day 1..N Overlay Trend Chart */}
      <Suspense
        fallback={
          <AnalyticalState
            kind="loading"
            title="Loading period overlay chart…"
            description="Preparing Day 1..N daily comparison series and data table."
          />
        }
      >
        <LazyCompareVisualCharts
          kind="periods"
          entry={entry}
          definitions={visibleDefinitions}
          currentDateFrom={data.current_date_from}
          currentDateTo={data.current_date_to}
          previousDateFrom={data.previous_date_from}
          previousDateTo={data.previous_date_to}
          currentQuality={data.current_quality}
          previousQuality={data.previous_quality}
        />
      </Suspense>
    </Stack>
  );
}
