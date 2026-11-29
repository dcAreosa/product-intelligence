import {
  Box,
  Button,
  Group,
  Paper,
  SegmentedControl,
  Stack,
  Table,
  Text,
  useComputedColorScheme,
} from "@mantine/core";
import { LineChart as LineChartIcon, Table as TableIcon } from "lucide-react";
import { useMemo, useState } from "react";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { DailyTrendPoint } from "../../api/analytics";
import type { GscDailyMetricPoint } from "../../api/gsc";
import { formatAnalyticalValue } from "../../domain/analyticalFormat";
import { buildDateSpine } from "../../domain/trendSeries";
import { SemanticPill } from "../analytical/SemanticPill";

export interface GscChannelTrendProps {
  kind: "gsc";
  dateFrom: string;
  dateTo: string;
  points: GscDailyMetricPoint[];
  timeZoneLabel?: string;
}

export interface Ga4ChannelTrendProps {
  kind: "ga4";
  dateFrom: string;
  dateTo: string;
  points: DailyTrendPoint[];
  currencyCode: string;
  revenueWithheld?: boolean;
  timeZoneLabel?: string;
}

export type ChannelTrendChartProps =
  GscChannelTrendProps | Ga4ChannelTrendProps;

export default function ChannelTrendChart(props: ChannelTrendChartProps) {
  const [showTable, setShowTable] = useState(false);
  const [gscMetric, setGscMetric] = useState<"clicks" | "impressions">(
    "clicks",
  );
  const [ga4Metric, setGa4Metric] = useState<"views" | "revenue">("views");

  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";
  const axisColor = dark ? "#cbd5e1" : "#475569";
  const gridColor = dark ? "#334155" : "#e2e8f0";
  const tooltipBg = dark ? "#1e293b" : "#ffffff";
  const tooltipBorder = dark ? "#475569" : "#cbd5e1";

  const spine = useMemo(
    () => buildDateSpine(props.dateFrom, props.dateTo),
    [props.dateFrom, props.dateTo],
  );

  if (props.kind === "gsc") {
    const byDate = new Map(props.points.map((p) => [p.report_date, p]));
    const rows = spine.map((d) => {
      const pt = byDate.get(d);
      return {
        date: d,
        shortDate: d.slice(5),
        value: pt
          ? gscMetric === "clicks"
            ? pt.clicks
            : pt.impressions
          : null,
        clicks: pt?.clicks ?? null,
        impressions: pt?.impressions ?? null,
        ctr: pt?.ctr ?? null,
        avgPosition: pt?.avg_position ?? null,
      };
    });
    const observedRows = rows.filter((r) => r.value !== null);
    const metricLabel =
      gscMetric === "clicks" ? "Organic Clicks" : "Organic Impressions";

    return (
      <Paper
        withBorder
        p="sm"
        role="region"
        aria-label="GSC property daily trend"
      >
        <Stack gap="xs">
          <Group justify="space-between" align="center" wrap="wrap" gap="xs">
            <Group gap="xs" wrap="wrap" align="center">
              <Text size="xs" fw={700}>
                Daily Organic Trend
              </Text>
              <SemanticPill tone="neutral">
                {observedRows.length} / {spine.length} observed days
              </SemanticPill>
              {props.timeZoneLabel && (
                <Text size="xs" c="dimmed">
                  {props.timeZoneLabel}
                </Text>
              )}
            </Group>

            <Group gap="xs" wrap="wrap">
              <SegmentedControl
                size="xs"
                aria-label="GSC trend metric"
                value={gscMetric}
                onChange={(v) => setGscMetric(v as "clicks" | "impressions")}
                data={[
                  { label: "Clicks", value: "clicks" },
                  { label: "Impressions", value: "impressions" },
                ]}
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

          <Text size="xs" c="dimmed">
            Days without recorded observations remain blank, not zero.
          </Text>

          {observedRows.length === 0 ? (
            <Text size="xs" c="dimmed">
              No daily GSC rows observed inside {props.dateFrom} →{" "}
              {props.dateTo}.
            </Text>
          ) : showTable ? (
            <Box
              tabIndex={0}
              role="region"
              aria-label="GSC daily trend data table"
              style={{ overflowX: "auto" }}
            >
              <Table striped verticalSpacing="xs" horizontalSpacing="sm">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Date</Table.Th>
                    <Table.Th ta="right">Clicks</Table.Th>
                    <Table.Th ta="right">Impressions</Table.Th>
                    <Table.Th ta="right">CTR</Table.Th>
                    <Table.Th ta="right">Avg Pos</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {observedRows.map((r) => (
                    <Table.Tr key={r.date}>
                      <Table.Td className="pip-tabular">{r.date}</Table.Td>
                      <Table.Td ta="right" className="pip-tabular">
                        {formatAnalyticalValue(r.clicks, "count")}
                      </Table.Td>
                      <Table.Td ta="right" className="pip-tabular">
                        {formatAnalyticalValue(r.impressions, "count")}
                      </Table.Td>
                      <Table.Td ta="right" className="pip-tabular">
                        {r.ctr !== null
                          ? formatAnalyticalValue(r.ctr, "ratio")
                          : "—"}
                      </Table.Td>
                      <Table.Td ta="right" className="pip-tabular">
                        {r.avgPosition !== null
                          ? formatAnalyticalValue(r.avgPosition, "rank")
                          : "—"}
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Box>
          ) : (
            <Box h={190} w="100%" aria-label={`Line chart for ${metricLabel}`}>
              <ResponsiveContainer
                width="100%"
                height={190}
                initialDimension={{ width: 640, height: 190 }}
              >
                <LineChart
                  data={rows}
                  margin={{ top: 6, right: 16, left: 4, bottom: 2 }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
                  <XAxis
                    dataKey="shortDate"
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
                    dataKey="value"
                    name={metricLabel}
                    stroke="#364fc7"
                    strokeWidth={2}
                    dot={{ r: 3 }}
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

  // GA4 Reported vs Attributed daily trend
  const activeGa4Metric = props.revenueWithheld ? "views" : ga4Metric;
  const byDate = new Map(props.points.map((p) => [p.report_date, p]));
  const rows = spine.map((d) => {
    const pt = byDate.get(d);
    if (!pt) {
      return {
        date: d,
        shortDate: d.slice(5),
        reported: null as number | null,
        attributed: null as number | null,
      };
    }
    return {
      date: d,
      shortDate: d.slice(5),
      reported:
        activeGa4Metric === "views"
          ? pt.reported.items_viewed
          : Number(pt.reported.item_revenue),
      attributed:
        activeGa4Metric === "views"
          ? pt.attributed.items_viewed
          : Number(pt.attributed.item_revenue),
    };
  });
  const observedRows = rows.filter(
    (r) => r.reported !== null || r.attributed !== null,
  );
  const unit = activeGa4Metric === "views" ? "count" : "currency";
  const metricLabel =
    activeGa4Metric === "views"
      ? "GA4 Items Viewed"
      : `GA4 Item Revenue (${props.currencyCode})`;

  return (
    <Paper
      withBorder
      p="sm"
      role="region"
      aria-label="GA4 property daily trend"
    >
      <Stack gap="xs">
        <Group justify="space-between" align="center" wrap="wrap" gap="xs">
          <Group gap="xs" wrap="wrap" align="center">
            <Text size="xs" fw={700}>
              Daily Reported vs. Attributed Trend
            </Text>
            <SemanticPill tone="neutral">
              {observedRows.length} / {spine.length} observed days
            </SemanticPill>
            {props.timeZoneLabel && (
              <Text size="xs" c="dimmed">
                {props.timeZoneLabel}
              </Text>
            )}
          </Group>

          <Group gap="xs" wrap="wrap">
            {!props.revenueWithheld && (
              <SegmentedControl
                size="xs"
                aria-label="GA4 trend metric"
                value={activeGa4Metric}
                onChange={(v) => setGa4Metric(v as "views" | "revenue")}
                data={[
                  { label: "Items Viewed", value: "views" },
                  {
                    label: `Item Revenue (${props.currencyCode})`,
                    value: "revenue",
                  },
                ]}
              />
            )}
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

        <Text size="xs" c="dimmed">
          Days without recorded observations remain blank, not zero.
        </Text>

        {observedRows.length === 0 ? (
          <Text size="xs" c="dimmed">
            No daily GA4 observations recorded inside {props.dateFrom} →{" "}
            {props.dateTo}.
          </Text>
        ) : showTable ? (
          <Box
            tabIndex={0}
            role="region"
            aria-label="GA4 daily trend data table"
            style={{ overflowX: "auto" }}
          >
            <Table striped verticalSpacing="xs" horizontalSpacing="sm">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Date</Table.Th>
                  <Table.Th ta="right">Reported ({metricLabel})</Table.Th>
                  <Table.Th ta="right">Attributed ({metricLabel})</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {observedRows.map((r) => (
                  <Table.Tr key={r.date}>
                    <Table.Td className="pip-tabular">{r.date}</Table.Td>
                    <Table.Td ta="right" className="pip-tabular">
                      {r.reported !== null
                        ? formatAnalyticalValue(
                            r.reported,
                            unit,
                            props.currencyCode,
                          )
                        : "—"}
                    </Table.Td>
                    <Table.Td ta="right" className="pip-tabular">
                      {r.attributed !== null
                        ? formatAnalyticalValue(
                            r.attributed,
                            unit,
                            props.currencyCode,
                          )
                        : "—"}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Box>
        ) : (
          <Box h={190} w="100%" aria-label={`Line chart for ${metricLabel}`}>
            <ResponsiveContainer
              width="100%"
              height={190}
              initialDimension={{ width: 640, height: 190 }}
            >
              <LineChart
                data={rows}
                margin={{ top: 6, right: 16, left: 4, bottom: 2 }}
              >
                <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
                <XAxis
                  dataKey="shortDate"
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
                  dataKey="reported"
                  name={`Reported ${metricLabel}`}
                  stroke="#64748b"
                  strokeWidth={2}
                  strokeDasharray="4 4"
                  dot={{ r: 3 }}
                  connectNulls={false}
                  isAnimationActive={false}
                />
                <Line
                  type="monotone"
                  dataKey="attributed"
                  name={`Attributed ${metricLabel}`}
                  stroke="#364fc7"
                  strokeWidth={2}
                  dot={{ r: 3 }}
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
