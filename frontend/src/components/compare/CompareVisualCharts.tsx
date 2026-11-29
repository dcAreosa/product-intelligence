import {
  Box,
  Button,
  Group,
  Paper,
  Select,
  Stack,
  Table,
  Text,
  Title,
  useComputedColorScheme,
} from "@mantine/core";
import {
  BarChart3,
  LineChart as LineChartIcon,
  Table as TableIcon,
} from "lucide-react";
import { useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type {
  AnalyticalQuality,
  ComparedProductEntry,
  MetricRegistryEntry,
  PeriodComparedProductEntry,
} from "../../api/intelligence";
import {
  decodeHtmlEntities,
  formatAnalyticalValue,
} from "../../domain/analyticalFormat";
import {
  buildDayAlignedPeriodSeries,
  evaluateComparisonSliceMetric,
  extractDailySeriesForMetric,
  formatMetricRowUnitLabel,
  mapMetricUnitToFormatUnit,
  resolveMetricCurrency,
} from "../../domain/comparisonPresentation";
import { SemanticPill } from "../analytical/SemanticPill";

export interface ProductComparisonChartProps {
  kind: "products";
  products: ComparedProductEntry[];
  definitions: MetricRegistryEntry[];
  quality?: AnalyticalQuality | null;
}

export interface PeriodComparisonChartProps {
  kind: "periods";
  entry: PeriodComparedProductEntry;
  definitions: MetricRegistryEntry[];
  currentDateFrom: string;
  currentDateTo: string;
  previousDateFrom: string;
  previousDateTo: string;
  currentQuality?: AnalyticalQuality | null;
  previousQuality?: AnalyticalQuality | null;
}

export type CompareVisualChartsProps =
  ProductComparisonChartProps | PeriodComparisonChartProps;

const PERIOD_TREND_METRIC_IDS = [
  "gsc_clicks",
  "gsc_impressions",
  "ga4_items_viewed",
  "ga4_items_purchased",
  "ga4_item_revenue",
  "ads_clicks",
  "ads_cost",
  "ads_conversion_value",
] as const;

export default function CompareVisualCharts(props: CompareVisualChartsProps) {
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";
  const axisColor = dark ? "#cbd5e1" : "#475569";
  const gridColor = dark ? "#334155" : "#e2e8f0";
  const tooltipBg = dark ? "#1e293b" : "#ffffff";
  const tooltipBorder = dark ? "#475569" : "#cbd5e1";

  const [showTable, setShowTable] = useState(false);

  const numericMetricDefs = useMemo(() => {
    if (props.kind === "products") {
      return props.definitions.filter(
        (d) => d.metric_id !== "woo_stock_status",
      );
    }
    const allowed = new Set<string>(PERIOD_TREND_METRIC_IDS);
    return props.definitions.filter((d) => allowed.has(d.metric_id));
  }, [props.kind, props.definitions]);

  const defaultMetricId = useMemo(() => {
    if (props.kind === "products") {
      const preferred = [
        "gsc_clicks",
        "ga4_items_viewed",
        "ga4_item_revenue",
        "ads_cost",
        "woo_price",
      ];
      for (const id of preferred) {
        if (numericMetricDefs.some((d) => d.metric_id === id)) return id;
      }
      return numericMetricDefs[0]?.metric_id ?? "";
    }
    for (const id of PERIOD_TREND_METRIC_IDS) {
      if (numericMetricDefs.some((d) => d.metric_id === id)) return id;
    }
    return numericMetricDefs[0]?.metric_id ?? "";
  }, [props.kind, numericMetricDefs]);

  const [selectedMetricId, setSelectedMetricId] = useState(defaultMetricId);

  const activeDef =
    numericMetricDefs.find((d) => d.metric_id === selectedMetricId) ??
    numericMetricDefs[0];

  if (!activeDef) {
    return null;
  }

  if (props.kind === "products") {
    const catalogCurrency = props.products[0]?.currency ?? "EUR";
    const metricCurrency = resolveMetricCurrency(
      activeDef,
      catalogCurrency,
      props.quality,
    );
    const unit = mapMetricUnitToFormatUnit(activeDef.metric_id, activeDef.unit);
    const unitLabel = formatMetricRowUnitLabel(activeDef, metricCurrency);

    const rows = props.products.map((p) => {
      const evaluated = evaluateComparisonSliceMetric({
        def: activeDef,
        slice: p.current,
        catalogCurrency: p.currency,
        quality: props.quality,
      });
      const isPlottable =
        evaluated.status === "observed" || evaluated.status === "observed_zero";
      const numVal =
        isPlottable && evaluated.displayValue !== null
          ? Number(evaluated.displayValue)
          : null;
      return {
        id: p.canonical_product_id,
        label: p.sku ?? `#${p.external_id}`,
        fullTitle: decodeHtmlEntities(p.canonical_title),
        value: numVal !== null && !Number.isNaN(numVal) ? numVal : null,
        displayValue: evaluated.displayValue,
        status: evaluated.status,
      };
    });

    const plottableCount = rows.filter((r) => r.value !== null).length;

    return (
      <Paper
        withBorder
        p="md"
        role="region"
        aria-label="Product comparison chart"
      >
        <Stack gap="sm">
          <Group justify="space-between" align="flex-end" wrap="wrap" gap="xs">
            <div>
              <Group gap="xs" wrap="wrap">
                <Title order={3} size="h4">
                  Visual Metric Comparison
                </Title>
                <SemanticPill tone="neutral">{unitLabel}</SemanticPill>
              </Group>
              <Text size="xs" c="dimmed">
                Only products with valid observed values for{" "}
                <strong>{activeDef.display_name}</strong> are plotted. Missing,
                ambiguous, or withheld values are omitted rather than drawn as
                zero.
              </Text>
            </div>

            <Group gap="xs" wrap="wrap">
              <Select
                aria-label="Chart metric"
                size="xs"
                w={220}
                value={activeDef.metric_id}
                onChange={(val) => {
                  if (val) setSelectedMetricId(val);
                }}
                data={numericMetricDefs.map((d) => ({
                  value: d.metric_id,
                  label: d.display_name,
                }))}
              />
              <Button
                size="compact-xs"
                variant="default"
                aria-pressed={showTable}
                leftSection={
                  showTable ? <BarChart3 size={13} /> : <TableIcon size={13} />
                }
                onClick={() => setShowTable((v) => !v)}
              >
                {showTable ? "Show Chart" : "Show Data Table"}
              </Button>
            </Group>
          </Group>

          {plottableCount === 0 ? (
            <Text size="xs" c="dimmed">
              No compared products have an observed, non-withheld value for{" "}
              <strong>{activeDef.display_name}</strong> in this reporting
              window.
            </Text>
          ) : showTable ? (
            <Box
              tabIndex={0}
              role="region"
              aria-label="Product comparison chart data table"
              style={{ overflowX: "auto" }}
            >
              <Table striped verticalSpacing="xs" horizontalSpacing="sm">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Product</Table.Th>
                    <Table.Th>Status</Table.Th>
                    <Table.Th ta="right">
                      {activeDef.display_name} ({unitLabel})
                    </Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {rows.map((r) => (
                    <Table.Tr key={r.id}>
                      <Table.Td>
                        <Text size="xs" fw={600}>
                          {r.fullTitle}
                        </Text>
                        <Text size="xs" ff="monospace" c="dimmed">
                          {r.label}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        <Text size="xs" c="dimmed">
                          {r.status}
                        </Text>
                      </Table.Td>
                      <Table.Td ta="right" className="pip-tabular">
                        {r.value !== null
                          ? formatAnalyticalValue(
                              r.displayValue,
                              unit,
                              metricCurrency,
                            )
                          : "—"}
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Box>
          ) : (
            <Box
              h={230}
              w="100%"
              aria-label={`Bar chart comparing ${activeDef.display_name}`}
            >
              <ResponsiveContainer
                width="100%"
                height={230}
                initialDimension={{ width: 640, height: 230 }}
              >
                <BarChart
                  data={rows}
                  margin={{ top: 8, right: 16, left: 4, bottom: 4 }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
                  <XAxis
                    dataKey="label"
                    tick={{ fill: axisColor, fontSize: 11 }}
                  />
                  <YAxis tick={{ fill: axisColor, fontSize: 11 }} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: tooltipBg,
                      borderColor: tooltipBorder,
                      fontSize: 12,
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: 12 }} />
                  <Bar
                    dataKey="value"
                    name={`${activeDef.display_name} (${unitLabel})`}
                    fill="#364fc7"
                    radius={[3, 3, 0, 0]}
                    isAnimationActive={false}
                  />
                </BarChart>
              </ResponsiveContainer>
            </Box>
          )}
        </Stack>
      </Paper>
    );
  }

  // Period comparison Day 1..N aligned chart (A1: evaluate current & previous
  // periods independently against their own quality and currency-compatibility rules)
  const curEval = evaluateComparisonSliceMetric({
    def: activeDef,
    slice: props.entry.current,
    catalogCurrency: props.entry.currency,
    quality: props.currentQuality,
  });
  const prevEval = evaluateComparisonSliceMetric({
    def: activeDef,
    slice: props.entry.previous,
    catalogCurrency: props.entry.currency,
    quality: props.previousQuality,
  });

  const curCurrencyCompatible =
    props.currentQuality?.currency_compatible !== false;
  const curAdsCurrencyCompatible =
    props.currentQuality?.ads_currency_compatible !== false;
  const prevCurrencyCompatible =
    props.previousQuality?.currency_compatible !== false;
  const prevAdsCurrencyCompatible =
    props.previousQuality?.ads_currency_compatible !== false;

  const curMetricCurrency = resolveMetricCurrency(
    activeDef,
    props.entry.currency,
    props.currentQuality,
  );
  const prevMetricCurrency = resolveMetricCurrency(
    activeDef,
    props.entry.currency,
    props.previousQuality,
  );
  const unit = mapMetricUnitToFormatUnit(activeDef.metric_id, activeDef.unit);
  const curUnitLabel = formatMetricRowUnitLabel(activeDef, curMetricCurrency);
  const prevUnitLabel = formatMetricRowUnitLabel(activeDef, prevMetricCurrency);

  const curWithheld =
    curEval.status === "withheld" || curEval.status === "ambiguous_identity";
  const prevWithheld =
    prevEval.status === "withheld" || prevEval.status === "ambiguous_identity";

  const curPts = curWithheld
    ? []
    : extractDailySeriesForMetric(
        props.entry.current,
        activeDef.metric_id,
        curCurrencyCompatible,
        curAdsCurrencyCompatible,
      );
  const prevPts = prevWithheld
    ? []
    : extractDailySeriesForMetric(
        props.entry.previous,
        activeDef.metric_id,
        prevCurrencyCompatible,
        prevAdsCurrencyCompatible,
      );

  const asymmetricWithheldNote =
    curWithheld && !prevWithheld
      ? `Current period series omitted (${curEval.reason ?? "withheld by currency/ambiguity policy"}).`
      : !curWithheld && prevWithheld
        ? `Previous period series omitted (${prevEval.reason ?? "withheld by currency/ambiguity policy"}).`
        : curWithheld && prevWithheld
          ? `Both period series omitted (${curEval.reason ?? prevEval.reason ?? "withheld by currency/ambiguity policy"}).`
          : null;

  const aligned = buildDayAlignedPeriodSeries({
    currentDateFrom: props.currentDateFrom,
    currentDateTo: props.currentDateTo,
    previousDateFrom: props.previousDateFrom,
    previousDateTo: props.previousDateTo,
    currentPoints: curPts,
    previousPoints: prevPts,
  });

  const observedRows = aligned.filter(
    (pt) => pt.currentValue !== null || pt.previousValue !== null,
  );

  return (
    <Paper
      withBorder
      p="md"
      role="region"
      aria-label="Period comparison Day 1 to N trend chart"
    >
      <Stack gap="sm">
        <Group justify="space-between" align="flex-end" wrap="wrap" gap="xs">
          <div>
            <Group gap="xs" wrap="wrap">
              <Title order={3} size="h4">
                Day 1..{aligned.length} Period Overlay
              </Title>
              <SemanticPill tone="neutral">
                {curPts.length} current · {prevPts.length} prior observed days
              </SemanticPill>
            </Group>
            <Text size="xs" c="dimmed">
              Current ({props.currentDateFrom} → {props.currentDateTo}) overlaid
              against Previous ({props.previousDateFrom} →{" "}
              {props.previousDateTo}) by relative day index. Days without
              recorded observations remain blank, not zero.
            </Text>
          </div>

          <Group gap="xs" wrap="wrap">
            <Select
              aria-label="Period chart metric"
              size="xs"
              w={220}
              value={activeDef.metric_id}
              onChange={(val) => {
                if (val) setSelectedMetricId(val);
              }}
              data={numericMetricDefs.map((d) => ({
                value: d.metric_id,
                label: d.display_name,
              }))}
            />
            <Button
              size="compact-xs"
              variant="default"
              aria-pressed={showTable}
              leftSection={
                showTable ? (
                  <LineChartIcon size={13} />
                ) : (
                  <TableIcon size={13} />
                )
              }
              onClick={() => setShowTable((v) => !v)}
            >
              {showTable ? "Show Chart" : "Show Data Table"}
            </Button>
          </Group>
        </Group>

        {asymmetricWithheldNote && (
          <Text size="xs" fw={600} c="dimmed" role="status">
            {asymmetricWithheldNote}
          </Text>
        )}

        {observedRows.length === 0 ? (
          <Text size="xs" c="dimmed">
            No daily observations recorded for{" "}
            <strong>{activeDef.display_name}</strong> in either the current or
            prior period (or metric withheld due to ambiguity/currency policy).
          </Text>
        ) : showTable ? (
          <Box
            tabIndex={0}
            role="region"
            aria-label="Period overlay daily data table"
            style={{ overflowX: "auto" }}
          >
            <Table striped verticalSpacing="xs" horizontalSpacing="sm">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Day</Table.Th>
                  <Table.Th>Prior Date</Table.Th>
                  <Table.Th ta="right">Prior ({prevUnitLabel})</Table.Th>
                  <Table.Th>Current Date</Table.Th>
                  <Table.Th ta="right">Current ({curUnitLabel})</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {observedRows.map((pt) => (
                  <Table.Tr key={pt.dayIndex}>
                    <Table.Td className="pip-tabular">{pt.dayLabel}</Table.Td>
                    <Table.Td className="pip-tabular">
                      {pt.previousDate}
                    </Table.Td>
                    <Table.Td ta="right" className="pip-tabular">
                      {pt.previousValue !== null
                        ? formatAnalyticalValue(
                            pt.previousValue,
                            unit,
                            prevMetricCurrency,
                          )
                        : "—"}
                    </Table.Td>
                    <Table.Td className="pip-tabular">
                      {pt.currentDate}
                    </Table.Td>
                    <Table.Td ta="right" className="pip-tabular">
                      {pt.currentValue !== null
                        ? formatAnalyticalValue(
                            pt.currentValue,
                            unit,
                            curMetricCurrency,
                          )
                        : "—"}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Box>
        ) : (
          <Box
            h={240}
            w="100%"
            aria-label={`Day 1 to ${aligned.length} line chart for ${activeDef.display_name}`}
          >
            <ResponsiveContainer
              width="100%"
              height={240}
              initialDimension={{ width: 640, height: 240 }}
            >
              <LineChart
                data={aligned}
                margin={{ top: 8, right: 16, left: 4, bottom: 4 }}
              >
                <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
                <XAxis
                  dataKey="dayLabel"
                  tick={{ fill: axisColor, fontSize: 11 }}
                />
                <YAxis tick={{ fill: axisColor, fontSize: 11 }} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: tooltipBg,
                    borderColor: tooltipBorder,
                    fontSize: 12,
                  }}
                />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Line
                  type="monotone"
                  dataKey="currentValue"
                  name={`Current (${props.currentDateFrom}..${props.currentDateTo})`}
                  stroke="#364fc7"
                  strokeWidth={2}
                  dot={{ r: 4 }}
                  connectNulls={false}
                  isAnimationActive={false}
                />
                <Line
                  type="monotone"
                  dataKey="previousValue"
                  name={`Previous (${props.previousDateFrom}..${props.previousDateTo})`}
                  stroke="#64748b"
                  strokeWidth={2}
                  strokeDasharray="4 4"
                  dot={{ r: 4 }}
                  connectNulls={false}
                  isAnimationActive={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </Box>
        )}
      </Stack>
    </Paper>
  );
}
