import {
  Anchor,
  Box,
  Button,
  Group,
  Paper,
  SegmentedControl,
  Select,
  Stack,
  Switch,
  Table,
  Text,
  Tooltip,
  useComputedColorScheme,
} from "@mantine/core";
import { Package } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import type {
  CategoryOption,
  CohortComparisonResponse,
  CohortKind,
  MetricDistributionStats,
  MetricRegistryEntry,
  UnifiedProductDetail,
  UnifiedProductListItem,
} from "../../api/intelligence";
import {
  categoryOptionKey,
  findDuplicateCategoryNames,
  formatCategoryOptionLabel,
} from "../../api/intelligence";
import {
  type AnalyticalMetricStatus,
  decodeHtmlEntities,
  formatAnalyticalValue,
} from "../../domain/analyticalFormat";
import {
  METRIC_SOURCE_GROUP_META,
  formatComparisonDeltaCell,
  formatMetricRowUnitLabel,
  mapMetricUnitToFormatUnit,
  resolveMetricCurrency,
} from "../../domain/comparisonPresentation";
import type { TranslatedApiError } from "../../query/errorTranslation";
import { AnalyticalState } from "../analytical/AnalyticalState";
import { ProductThumbnail } from "../products/ProductThumbnail";
import {
  type MetricProvenancePayload,
  MetricValue,
} from "../analytical/MetricValue";
import { SemanticPill } from "../analytical/SemanticPill";
import type { PriceTaxBasis } from "../../domain/priceTaxBasis";
import { CompareProductPicker } from "./CompareProductPicker";

const MONETARY_GA4 = new Set(["ga4_item_revenue"]);
const MONETARY_ADS = new Set(["ads_cost", "ads_conversion_value", "ads_cpc"]);

function QuartileRangeBar({
  min,
  q25,
  median,
  q75,
  max,
  target,
  dark,
  label,
}: {
  min: number;
  q25: number;
  median: number;
  q75: number;
  max: number;
  target: number | null;
  dark: boolean;
  label: string;
}) {
  const span = max - min;
  const pct = (v: number) =>
    span <= 0 ? 50 : Math.max(4, Math.min(96, ((v - min) / span) * 92 + 4));

  const xQ25 = pct(q25);
  const xMed = pct(median);
  const xQ75 = pct(q75);
  const xTarget = target !== null ? pct(target) : null;

  const trackColor = dark ? "#475569" : "#cbd5e1";
  const boxFill = dark ? "#1e3a8a" : "#dbeafe";
  const boxStroke = dark ? "#60a5fa" : "#2563eb";
  const medColor = dark ? "#f8fafc" : "#0f172a";
  const targetFill = dark ? "#fbbf24" : "#b45309";

  return (
    <svg
      width={140}
      height={24}
      viewBox="0 0 100 20"
      role="img"
      aria-label={label}
      style={{ display: "block" }}
    >
      {/* Min-to-Max Whisker */}
      <line
        x1={4}
        y1={10}
        x2={96}
        y2={10}
        stroke={trackColor}
        strokeWidth={2}
      />
      <line
        x1={4}
        y1={6}
        x2={4}
        y2={14}
        stroke={trackColor}
        strokeWidth={1.5}
      />
      <line
        x1={96}
        y1={6}
        x2={96}
        y2={14}
        stroke={trackColor}
        strokeWidth={1.5}
      />
      {/* Type-7 IQR Q25..Q75 Box */}
      <rect
        x={Math.min(xQ25, xQ75)}
        y={5}
        width={Math.max(2, Math.abs(xQ75 - xQ25))}
        height={10}
        rx={2}
        fill={boxFill}
        stroke={boxStroke}
        strokeWidth={1.2}
      />
      {/* Median Tick */}
      <line
        x1={xMed}
        y1={3.5}
        x2={xMed}
        y2={16.5}
        stroke={medColor}
        strokeWidth={2}
      />
      {/* Target Marker Diamond */}
      {xTarget !== null && (
        <polygon
          points={`${xTarget},3 ${xTarget + 3.5},10 ${xTarget},17 ${xTarget - 3.5},10`}
          fill={targetFill}
        />
      )}
    </svg>
  );
}

export interface CohortBenchmarkPanelProps {
  sourceCode: string;
  storeName: string;
  dateFrom: string;
  dateTo: string;
  targetId: number | null;
  targetDetail: UnifiedProductDetail | undefined;
  cohortType: Exclude<CohortKind, "explicit_products">;
  selectedCategoryKey: string | null;
  targetCategoryOptions: CategoryOption[];
  excludeTarget: boolean;
  data: CohortComparisonResponse | undefined;
  visibleDefinitions: MetricRegistryEntry[];
  isLoading: boolean;
  error: TranslatedApiError | null;
  productsBrowseHref: string;
  buildDetailHref: (canonicalId: number) => string;
  returnTo: string;
  onSelectTarget: (item: UnifiedProductListItem) => void;
  onClearTarget: () => void;
  onCohortTypeChange: (next: Exclude<CohortKind, "explicit_products">) => void;
  onCategoryChange: (nextKey: string | null) => void;
  onExcludeTargetChange: (exclude: boolean) => void;
  onRetry: () => void;
  onInspectProvenance: (payload: MetricProvenancePayload) => void;
  priceTaxBasis?: PriceTaxBasis | null;
}

export function CohortBenchmarkPanel({
  sourceCode,
  storeName,
  dateFrom,
  dateTo,
  targetId,
  targetDetail,
  cohortType,
  selectedCategoryKey,
  targetCategoryOptions,
  excludeTarget,
  data,
  visibleDefinitions,
  isLoading,
  error,
  productsBrowseHref,
  buildDetailHref,
  returnTo,
  onSelectTarget,
  onClearTarget,
  onCohortTypeChange,
  onCategoryChange,
  onExcludeTargetChange,
  onRetry,
  onInspectProvenance,
  priceTaxBasis,
}: CohortBenchmarkPanelProps) {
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
          title="Select a target product to benchmark against its peer cohort"
          description={`Choose an actual product in ${storeName} below, or launch Cohort Benchmarking from any Product Detail view. Peer quartiles require at least 3 observed products (MIN_BENCHMARK_OBSERVED_SIZE = 3).`}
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

  const targetTitle = targetDetail
    ? decodeHtmlEntities(targetDetail.canonical_title)
    : data
      ? decodeHtmlEntities(data.target.canonical_title)
      : `Product #${targetId}`;

  const distByMetricId = new Map<string, MetricDistributionStats>();
  if (data) {
    for (const d of data.distributions) {
      distByMetricId.set(d.metric_id, d);
    }
  }

  const ga4CurrencyMismatch = data?.quality.currency_compatible === false;
  const adsCurrencyMismatch = data?.quality.ads_currency_compatible === false;

  const evaluateRow = (
    def: MetricRegistryEntry,
    dist: MetricDistributionStats,
  ) => {
    const currency = resolveMetricCurrency(
      def,
      data?.cohort_selection.currency ?? "EUR",
      data?.quality,
    );
    const unit = mapMetricUnitToFormatUnit(def.metric_id, def.unit);
    const subCent =
      def.metric_id === "ads_cost" ||
      def.metric_id === "ads_conversion_value" ||
      def.metric_id === "ads_cpc";
    const isWithheldCurrency =
      (MONETARY_GA4.has(def.metric_id) && ga4CurrencyMismatch) ||
      (MONETARY_ADS.has(def.metric_id) && adsCurrencyMismatch);

    const targetMissing =
      dist.target_value === null ||
      dist.target_value === undefined ||
      dist.target_value === "";

    const targetStatus: AnalyticalMetricStatus = isWithheldCurrency
      ? "withheld"
      : targetMissing
        ? "not_observed"
        : Number(dist.target_value) === 0
          ? "observed_zero"
          : "observed";

    const insufficient =
      isWithheldCurrency ||
      dist.insufficient_evidence ||
      dist.observed_count < 3;

    const minNum = dist.min_value !== null ? Number(dist.min_value) : null;
    const q25Num = dist.q25_value !== null ? Number(dist.q25_value) : null;
    const medNum =
      dist.median_value !== null ? Number(dist.median_value) : null;
    const q75Num = dist.q75_value !== null ? Number(dist.q75_value) : null;
    const maxNum = dist.max_value !== null ? Number(dist.max_value) : null;
    const targetNum = !targetMissing ? Number(dist.target_value) : null;

    const canPlotBar =
      !insufficient &&
      minNum !== null &&
      q25Num !== null &&
      medNum !== null &&
      q75Num !== null &&
      maxNum !== null &&
      !Number.isNaN(minNum) &&
      !Number.isNaN(maxNum);

    return {
      currency,
      unit,
      subCent,
      isWithheldCurrency,
      targetStatus,
      insufficient,
      canPlotBar,
      minNum,
      q25Num,
      medNum,
      q75Num,
      maxNum,
      targetNum:
        targetNum !== null && !Number.isNaN(targetNum) ? targetNum : null,
    };
  };

  return (
    <Stack gap="md">
      {/* Target & Cohort Definition Controls */}
      <Paper withBorder p="md">
        <Stack gap="sm">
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
                testId={`cohort-target-thumb-${targetId}`}
              />
              <Stack gap={2}>
                <Group gap="xs" wrap="wrap">
                  <Anchor
                    component={Link}
                    to={buildDetailHref(targetId)}
                    state={{ returnTo, returnLabel: "Cohort Benchmark" }}
                    size="sm"
                    fw={700}
                    style={{ color: linkColor }}
                  >
                    {targetTitle}
                  </Anchor>
                  {data && (
                    <SemanticPill tone="accent">
                      {data.cohort_selection.eligible_cohort_size} eligible{" "}
                      {data.cohort_selection.eligible_cohort_size === 1
                        ? "peer"
                        : "peers"}
                    </SemanticPill>
                  )}
                </Group>
                <Text size="xs" ff="monospace" c="dimmed">
                  Target Canonical #{targetId} · {sourceCode}
                  {data?.cohort_selection.selected_category
                    ? ` · Category: ${decodeHtmlEntities(data.cohort_selection.selected_category)}`
                    : ""}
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

          <Group gap="md" wrap="wrap" align="flex-end">
            <div>
              <Text size="xs" fw={600} mb={4}>
                Cohort Definition
              </Text>
              <SegmentedControl
                aria-label="Cohort definition scope"
                size="xs"
                value={cohortType}
                onChange={(val) =>
                  onCohortTypeChange(
                    val as Exclude<CohortKind, "explicit_products">,
                  )
                }
                data={[
                  { label: "Same Category", value: "same_category" },
                  {
                    label: "Store Catalog (Published)",
                    value: "filtered_catalog",
                  },
                ]}
              />
            </div>

            {cohortType === "same_category" &&
              targetCategoryOptions.length > 0 && (
                <Select
                  aria-label="Cohort category"
                  label="Assigned Category"
                  size="xs"
                  w={280}
                  value={selectedCategoryKey}
                  onChange={onCategoryChange}
                  data={(() => {
                    const dupNames = findDuplicateCategoryNames(
                      targetCategoryOptions,
                    );
                    return targetCategoryOptions.map((opt) => ({
                      value: categoryOptionKey(opt),
                      label: formatCategoryOptionLabel(opt, dupNames),
                    }));
                  })()}
                />
              )}

            <Switch
              size="xs"
              label="Exclude target from peer statistics"
              checked={excludeTarget}
              onChange={(e) => onExcludeTargetChange(e.currentTarget.checked)}
            />
          </Group>

          {data && (
            <Stack gap={2}>
              <Text size="xs" c="dimmed">
                <strong>Population:</strong>{" "}
                {data.cohort_selection.eligible_cohort_size} eligible peer{" "}
                {data.cohort_selection.eligible_cohort_size === 1
                  ? "product"
                  : "products"}{" "}
                ({data.cohort_selection.eligible_before_exclusion_count} before
                target exclusion,{" "}
                {data.cohort_selection.canonical_deduplicated_members_removed}{" "}
                canonical duplicates deduplicated, currency{" "}
                <strong>{data.cohort_selection.currency}</strong>).
              </Text>
              <Text size="xs" c="dimmed">
                <strong>Statistical convention:</strong>{" "}
                {data.percentile_convention_note} Percentiles and quartile bands
                are withheld whenever fewer than 3 peers have recorded
                observations.
              </Text>
              {data.cohort_selection.category_membership_note && (
                <Text size="xs" c="dimmed">
                  {data.cohort_selection.category_membership_note}
                </Text>
              )}
            </Stack>
          )}

          {showPicker && (
            <CompareProductPicker
              mode="single"
              sourceCode={sourceCode}
              storeName={storeName}
              dateFrom={dateFrom}
              dateTo={dateTo}
              selectedIds={[targetId]}
              onSelect={(item) => {
                setShowPicker(false);
                onSelectTarget(item);
              }}
            />
          )}
        </Stack>
      </Paper>

      {error ? (
        <Stack gap="md">
          <AnalyticalState
            kind={
              error.kind === "unauthorized" || error.kind === "forbidden"
                ? "unauthorized"
                : "error"
            }
            title="Unable to compute cohort benchmark"
            error={error}
            actionLabel="Retry cohort benchmark"
            onAction={onRetry}
          />
          <Group gap="xs">
            <Button size="xs" variant="subtle" onClick={onClearTarget}>
              Choose another target
            </Button>
            {cohortType === "same_category" && (
              <Button
                size="xs"
                variant="default"
                onClick={() => onCohortTypeChange("filtered_catalog")}
              >
                Switch to Store Catalog Cohort
              </Button>
            )}
          </Group>
        </Stack>
      ) : isLoading || !data ? (
        <AnalyticalState
          kind="loading"
          title={`Computing cohort benchmark for ${targetTitle}…`}
          description="Resolving eligible peer products and Type-7 quartile distributions."
        />
      ) : (
        <>
          {/* Desktop Quartile Benchmark Table */}
          <Paper withBorder p="sm" visibleFrom="sm">
            <Box
              tabIndex={0}
              role="region"
              aria-label="Cohort benchmark distribution table"
              style={{ overflowX: "auto" }}
            >
              <Table striped verticalSpacing="xs" horizontalSpacing="sm">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Metric</Table.Th>
                    <Table.Th ta="right">Observed / Eligible</Table.Th>
                    <Table.Th ta="right">Target</Table.Th>
                    <Table.Th>
                      Type-7 Quartiles (Min · Q25 · Med · Q75 · Max)
                    </Table.Th>
                    <Table.Th ta="right">Percentile</Table.Th>
                    <Table.Th ta="right">Diff vs Median</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {visibleDefinitions
                    .filter((def) => distByMetricId.has(def.metric_id))
                    .map((def) => {
                      const dist = distByMetricId.get(def.metric_id);
                      if (!dist) return null;
                      const ev = evaluateRow(def, dist);
                      const rowUnit = formatMetricRowUnitLabel(
                        def,
                        ev.currency,
                        priceTaxBasis,
                      );
                      const groupMeta =
                        METRIC_SOURCE_GROUP_META[def.source_system];
                      const diffFormatted =
                        !ev.insufficient && dist.difference_from_median
                          ? formatComparisonDeltaCell(
                              dist.difference_from_median,
                              def,
                              ev.currency,
                            )
                          : null;

                      return (
                        <Table.Tr key={def.metric_id}>
                          <Table.Td>
                            <Stack gap={2}>
                              <Tooltip label={def.notes} multiline w={260}>
                                <Text
                                  size="xs"
                                  fw={600}
                                  style={{ cursor: "help" }}
                                >
                                  {def.display_name}
                                </Text>
                              </Tooltip>
                              <Text size="xs" c="dimmed">
                                {groupMeta.short} · {rowUnit}
                              </Text>
                            </Stack>
                          </Table.Td>

                          <Table.Td ta="right" className="pip-tabular">
                            <Text size="xs" fw={600}>
                              {dist.observed_count} / {dist.eligible_count}
                            </Text>
                            {dist.ambiguous_withheld_count > 0 && (
                              <Text size="xs" c="dimmed">
                                ({dist.ambiguous_withheld_count} ambig.)
                              </Text>
                            )}
                          </Table.Td>

                          <Table.Td ta="right">
                            <MetricValue
                              value={
                                ev.isWithheldCurrency ? null : dist.target_value
                              }
                              status={ev.targetStatus}
                              unit={ev.unit}
                              currency={ev.currency}
                              subCentPrecision={ev.subCent}
                              metricLabel={`Target ${def.display_name}`}
                              reason={
                                ev.isWithheldCurrency
                                  ? "Withheld due to currency mismatch between catalog and analytics property."
                                  : null
                              }
                              onInspectProvenance={onInspectProvenance}
                            />
                          </Table.Td>

                          <Table.Td>
                            {ev.isWithheldCurrency ? (
                              <MetricValue
                                value={null}
                                status="withheld"
                                unit={ev.unit}
                                metricLabel={`Cohort ${def.display_name}`}
                                reason="Cohort monetary distribution withheld due to currency mismatch."
                                onInspectProvenance={onInspectProvenance}
                              />
                            ) : ev.insufficient ? (
                              <MetricValue
                                value={null}
                                status="insufficient_evidence"
                                unit={ev.unit}
                                metricLabel={`Cohort ${def.display_name}`}
                                reason={
                                  dist.insufficient_evidence_reason ??
                                  `Fewer than 3 observed peers (${dist.observed_count} of ${dist.eligible_count} observed); quartiles and percentiles withheld.`
                                }
                                onInspectProvenance={onInspectProvenance}
                              />
                            ) : (
                              <Stack gap={3}>
                                {ev.canPlotBar &&
                                  ev.minNum !== null &&
                                  ev.q25Num !== null &&
                                  ev.medNum !== null &&
                                  ev.q75Num !== null &&
                                  ev.maxNum !== null && (
                                    <QuartileRangeBar
                                      min={ev.minNum}
                                      q25={ev.q25Num}
                                      median={ev.medNum}
                                      q75={ev.q75Num}
                                      max={ev.maxNum}
                                      target={ev.targetNum}
                                      dark={dark}
                                      label={`${def.display_name} Type-7 quartile range: min ${dist.min_value}, Q25 ${dist.q25_value}, median ${dist.median_value}, Q75 ${dist.q75_value}, max ${dist.max_value}`}
                                    />
                                  )}
                                <Text
                                  size="xs"
                                  c="dimmed"
                                  className="pip-tabular"
                                  style={{ whiteSpace: "nowrap" }}
                                >
                                  {formatAnalyticalValue(
                                    dist.min_value,
                                    ev.unit,
                                    ev.currency,
                                    ev.subCent,
                                  )}{" "}
                                  ·{" "}
                                  {formatAnalyticalValue(
                                    dist.q25_value,
                                    ev.unit,
                                    ev.currency,
                                    ev.subCent,
                                  )}{" "}
                                  ·{" "}
                                  <strong>
                                    {formatAnalyticalValue(
                                      dist.median_value,
                                      ev.unit,
                                      ev.currency,
                                      ev.subCent,
                                    )}
                                  </strong>{" "}
                                  ·{" "}
                                  {formatAnalyticalValue(
                                    dist.q75_value,
                                    ev.unit,
                                    ev.currency,
                                    ev.subCent,
                                  )}{" "}
                                  ·{" "}
                                  {formatAnalyticalValue(
                                    dist.max_value,
                                    ev.unit,
                                    ev.currency,
                                    ev.subCent,
                                  )}
                                </Text>
                              </Stack>
                            )}
                          </Table.Td>

                          <Table.Td ta="right">
                            {ev.insufficient ? (
                              <Text size="xs" c="dimmed">
                                Withheld
                              </Text>
                            ) : dist.target_percentile_rank !== null ? (
                              <SemanticPill tone="accent">
                                P{dist.target_percentile_rank.toFixed(1)}
                              </SemanticPill>
                            ) : (
                              <Text size="xs" c="dimmed">
                                —
                              </Text>
                            )}
                          </Table.Td>

                          <Table.Td ta="right">
                            {ev.insufficient ? (
                              <Text size="xs" c="dimmed">
                                —
                              </Text>
                            ) : diffFormatted && diffFormatted.comparable ? (
                              <Text
                                size="xs"
                                fw={600}
                                className="pip-tabular"
                                style={{ whiteSpace: "nowrap" }}
                              >
                                {diffFormatted.text}
                              </Text>
                            ) : (
                              <Text size="xs" c="dimmed">
                                —
                              </Text>
                            )}
                          </Table.Td>
                        </Table.Tr>
                      );
                    })}
                </Table.Tbody>
              </Table>
            </Box>
          </Paper>

          {/* Mobile Cohort Cards (< 768px) */}
          <Stack
            gap="xs"
            hiddenFrom="sm"
            aria-label="Mobile cohort benchmark cards"
          >
            {visibleDefinitions
              .filter((def) => distByMetricId.has(def.metric_id))
              .map((def) => {
                const dist = distByMetricId.get(def.metric_id);
                if (!dist) return null;
                const ev = evaluateRow(def, dist);
                return (
                  <Paper key={def.metric_id} withBorder p="xs">
                    <Stack gap={4}>
                      <Group justify="space-between" gap="xs">
                        <Text size="xs" fw={700}>
                          {def.display_name}
                        </Text>
                        <Text size="xs" c="dimmed" className="pip-tabular">
                          {dist.observed_count}/{dist.eligible_count} obs
                        </Text>
                      </Group>
                      <Group justify="space-between">
                        <Text size="xs" c="dimmed">
                          Target:
                        </Text>
                        <MetricValue
                          value={
                            ev.isWithheldCurrency ? null : dist.target_value
                          }
                          status={ev.targetStatus}
                          unit={ev.unit}
                          currency={ev.currency}
                          subCentPrecision={ev.subCent}
                          metricLabel={`Target ${def.display_name}`}
                          onInspectProvenance={onInspectProvenance}
                        />
                      </Group>
                      {ev.insufficient ? (
                        <Group justify="space-between">
                          <Text size="xs" c="dimmed">
                            Cohort Quartiles:
                          </Text>
                          <MetricValue
                            value={null}
                            status={
                              ev.isWithheldCurrency
                                ? "withheld"
                                : "insufficient_evidence"
                            }
                            unit={ev.unit}
                            metricLabel={`Cohort ${def.display_name}`}
                            reason={dist.insufficient_evidence_reason}
                            onInspectProvenance={onInspectProvenance}
                          />
                        </Group>
                      ) : (
                        <>
                          <Group justify="space-between">
                            <Text size="xs" c="dimmed">
                              Median / Percentile:
                            </Text>
                            <Group gap={6}>
                              <Text size="xs" fw={600} className="pip-tabular">
                                {formatAnalyticalValue(
                                  dist.median_value,
                                  ev.unit,
                                  ev.currency,
                                  ev.subCent,
                                )}
                              </Text>
                              {dist.target_percentile_rank !== null && (
                                <SemanticPill tone="accent">
                                  P{dist.target_percentile_rank.toFixed(1)}
                                </SemanticPill>
                              )}
                            </Group>
                          </Group>
                          <Text size="xs" c="dimmed" className="pip-tabular">
                            Range:{" "}
                            {formatAnalyticalValue(
                              dist.min_value,
                              ev.unit,
                              ev.currency,
                              ev.subCent,
                            )}{" "}
                            –{" "}
                            {formatAnalyticalValue(
                              dist.max_value,
                              ev.unit,
                              ev.currency,
                              ev.subCent,
                            )}
                          </Text>
                        </>
                      )}
                    </Stack>
                  </Paper>
                );
              })}
          </Stack>
        </>
      )}
    </Stack>
  );
}
