import {
  Box,
  Button,
  Group,
  Paper,
  Stack,
  Table,
  Text,
  Title,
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
import type { UnifiedProductPerformance } from "../../api/intelligence";
import {
  formatAnalyticalValue,
  formatAvailabilityStateLabel,
} from "../../domain/analyticalFormat";
import type { StoreCapabilities } from "../../domain/capabilities";
import {
  buildGapHonestAdsSeries,
  buildGapHonestGa4Series,
  buildGapHonestGscSeries,
} from "../../domain/trendSeries";
import { computeInclusiveDays } from "../../routing/urlState";
import { SemanticPill } from "../analytical/SemanticPill";

export interface ProductTrendChartsProps {
  performance: UnifiedProductPerformance;
  capabilities: StoreCapabilities;
}

function shortDateTick(iso: string): string {
  return iso.length >= 10 ? iso.slice(5, 10) : iso;
}

export default function ProductTrendCharts({
  performance,
  capabilities,
}: ProductTrendChartsProps) {
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";

  const [showGscTable, setShowGscTable] = useState(false);
  const [showGa4Table, setShowGa4Table] = useState(false);
  const [showAdsTable, setShowAdsTable] = useState(false);

  const axisColor = dark ? "#cbd5e1" : "#475569";
  const gridColor = dark ? "#334155" : "#e2e8f0";
  const tooltipBg = dark ? "#1e293b" : "#ffffff";
  const tooltipBorder = dark ? "#475569" : "#cbd5e1";

  const requestedDays = useMemo(() => {
    const days = computeInclusiveDays(
      performance.date_from,
      performance.date_to,
    );
    return Number.isFinite(days) && days > 0 ? days : null;
  }, [performance.date_from, performance.date_to]);

  const gscSeries = useMemo(
    () =>
      buildGapHonestGscSeries(
        performance.gsc.daily_trend,
        performance.date_from,
        performance.date_to,
      ),
    [performance.gsc.daily_trend, performance.date_from, performance.date_to],
  );

  const currencyCompatible = performance.quality?.currency_compatible !== false;
  const ga4Currency = performance.ga4.currency_code ?? "EUR";

  const ga4Series = useMemo(
    () =>
      buildGapHonestGa4Series(
        performance.ga4.daily_trend,
        performance.date_from,
        performance.date_to,
        currencyCompatible,
      ),
    [
      performance.ga4.daily_trend,
      performance.date_from,
      performance.date_to,
      currencyCompatible,
    ],
  );

  const adsCurrencyCompatible =
    performance.quality?.ads_currency_compatible !== false;
  const adsCurrency = performance.ads?.currency_code ?? "EUR";
  const adsSeries = useMemo(
    () =>
      buildGapHonestAdsSeries(
        performance.ads?.daily_trend ?? [],
        performance.date_from,
        performance.date_to,
        adsCurrencyCompatible,
      ),
    [
      performance.ads?.daily_trend,
      performance.date_from,
      performance.date_to,
      adsCurrencyCompatible,
    ],
  );

  const gscObservedDays = performance.gsc.daily_trend.length;
  const ga4ObservedDays = performance.ga4.daily_trend.length;
  const adsObservedDays = performance.ads?.daily_trend.length ?? 0;

  const formatObservedWindowNote = (observed: number) =>
    requestedDays !== null
      ? `${observed} of ${requestedDays} ${requestedDays === 1 ? "day" : "days"} observed`
      : `${observed} observed ${observed === 1 ? "day" : "days"}`;

  return (
    <Stack gap="md">
      {/* 1. Organic Search (GSC) Daily Trend */}
      {capabilities.channels.hasGsc && (
        <Paper
          withBorder
          p="md"
          role="region"
          aria-label="Organic Search GSC daily trend"
        >
          <Stack gap="sm">
            <Group
              justify="space-between"
              align="flex-start"
              wrap="wrap"
              gap="xs"
            >
              <div>
                <Group gap="xs" wrap="wrap">
                  <Title order={3} size="h4">
                    Organic Search (GSC) Daily Trend
                  </Title>
                  <SemanticPill
                    tone={
                      formatAvailabilityStateLabel(
                        performance.gsc.availability.state,
                      ).tone
                    }
                  >
                    {formatObservedWindowNote(gscObservedDays)}
                  </SemanticPill>
                </Group>
                <Text size="xs" c="dimmed">
                  Search page/day grain ({performance.date_from} →{" "}
                  {performance.date_to}). Days without recorded observations
                  remain blank, not zero.
                </Text>
              </div>
              <Button
                size="compact-xs"
                variant="default"
                aria-pressed={showGscTable}
                leftSection={
                  showGscTable ? (
                    <LineChartIcon size={13} />
                  ) : (
                    <TableIcon size={13} />
                  )
                }
                onClick={() => setShowGscTable((v) => !v)}
              >
                {showGscTable ? "Show Chart" : "Show Data Table"}
              </Button>
            </Group>

            {gscObservedDays === 0 ? (
              <Text size="xs" c="dimmed">
                {performance.gsc.availability.note ||
                  "No GSC daily observations recorded in this window."}
              </Text>
            ) : showGscTable ? (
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
                      <Table.Th ta="right">Avg Position</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {performance.gsc.daily_trend.map((pt) => (
                      <Table.Tr key={pt.report_date}>
                        <Table.Td className="pip-tabular">
                          {pt.report_date}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {formatAnalyticalValue(pt.clicks, "count")}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {formatAnalyticalValue(pt.impressions, "count")}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {formatAnalyticalValue(pt.ctr, "ratio")}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {formatAnalyticalValue(pt.avg_position, "rank")}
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
                aria-label="GSC clicks and impressions chart"
              >
                <ResponsiveContainer
                  width="100%"
                  height={240}
                  initialDimension={{ width: 640, height: 240 }}
                >
                  <LineChart
                    data={gscSeries}
                    margin={{ top: 8, right: 16, left: 0, bottom: 4 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
                    <XAxis
                      dataKey="date"
                      tickFormatter={shortDateTick}
                      tick={{ fill: axisColor, fontSize: 11 }}
                    />
                    <YAxis
                      yAxisId="clicks"
                      tick={{ fill: axisColor, fontSize: 11 }}
                      allowDecimals={false}
                    />
                    <YAxis
                      yAxisId="impressions"
                      orientation="right"
                      tick={{ fill: axisColor, fontSize: 11 }}
                      allowDecimals={false}
                    />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: tooltipBg,
                        borderColor: tooltipBorder,
                        fontSize: 12,
                      }}
                    />
                    <Legend wrapperStyle={{ fontSize: 12 }} />
                    <Line
                      yAxisId="clicks"
                      type="monotone"
                      dataKey="clicks"
                      name="GSC Clicks"
                      stroke="#4f46e5"
                      strokeWidth={2}
                      dot={{ r: 4 }}
                      connectNulls={false}
                      isAnimationActive={false}
                    />
                    <Line
                      yAxisId="impressions"
                      type="monotone"
                      dataKey="impressions"
                      name="GSC Impressions"
                      stroke="#0d9488"
                      strokeWidth={2}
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
      )}

      {/* 2. Behavioral (GA4) Daily Trend */}
      {capabilities.channels.hasGa4 && (
        <Paper
          withBorder
          p="md"
          role="region"
          aria-label="Behavioral GA4 daily trend"
        >
          <Stack gap="sm">
            <Group
              justify="space-between"
              align="flex-start"
              wrap="wrap"
              gap="xs"
            >
              <div>
                <Group gap="xs" wrap="wrap">
                  <Title order={3} size="h4">
                    Behavioral (GA4) Daily Trend
                  </Title>
                  <SemanticPill
                    tone={
                      formatAvailabilityStateLabel(
                        performance.ga4.availability.state,
                      ).tone
                    }
                  >
                    {formatObservedWindowNote(ga4ObservedDays)}
                  </SemanticPill>
                  {!currencyCompatible && (
                    <SemanticPill tone="warn">
                      GA4 Item Revenue Withheld (Currency Mismatch)
                    </SemanticPill>
                  )}
                </Group>
                <Text size="xs" c="dimmed">
                  Event-based GA4 item/day grain, distinct from WooCommerce
                  orders. Days without recorded observations remain blank, not
                  zero.
                </Text>
              </div>
              <Button
                size="compact-xs"
                variant="default"
                aria-pressed={showGa4Table}
                leftSection={
                  showGa4Table ? (
                    <LineChartIcon size={13} />
                  ) : (
                    <TableIcon size={13} />
                  )
                }
                onClick={() => setShowGa4Table((v) => !v)}
              >
                {showGa4Table ? "Show Chart" : "Show Data Table"}
              </Button>
            </Group>

            {ga4ObservedDays === 0 ? (
              <Text size="xs" c="dimmed">
                {performance.ga4.availability.note ||
                  "No GA4 daily observations recorded in this window."}
              </Text>
            ) : showGa4Table ? (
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
                      <Table.Th ta="right">Items Viewed</Table.Th>
                      <Table.Th ta="right">Add to Cart</Table.Th>
                      <Table.Th ta="right">Items Purchased</Table.Th>
                      <Table.Th ta="right">
                        GA4 Item Revenue ({ga4Currency})
                      </Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {performance.ga4.daily_trend.map((pt) => (
                      <Table.Tr key={pt.report_date}>
                        <Table.Td className="pip-tabular">
                          {pt.report_date}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {formatAnalyticalValue(pt.items_viewed, "count")}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {formatAnalyticalValue(
                            pt.items_added_to_cart,
                            "count",
                          )}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {formatAnalyticalValue(pt.items_purchased, "count")}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {currencyCompatible
                            ? formatAnalyticalValue(
                                pt.item_revenue,
                                "currency",
                                ga4Currency,
                              )
                            : "Withheld"}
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
                aria-label="GA4 item views and revenue chart"
              >
                <ResponsiveContainer
                  width="100%"
                  height={240}
                  initialDimension={{ width: 640, height: 240 }}
                >
                  <LineChart
                    data={ga4Series}
                    margin={{ top: 8, right: 16, left: 0, bottom: 4 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
                    <XAxis
                      dataKey="date"
                      tickFormatter={shortDateTick}
                      tick={{ fill: axisColor, fontSize: 11 }}
                    />
                    <YAxis
                      yAxisId="counts"
                      tick={{ fill: axisColor, fontSize: 11 }}
                      allowDecimals={false}
                    />
                    {currencyCompatible && (
                      <YAxis
                        yAxisId="revenue"
                        orientation="right"
                        tick={{ fill: axisColor, fontSize: 11 }}
                      />
                    )}
                    <Tooltip
                      contentStyle={{
                        backgroundColor: tooltipBg,
                        borderColor: tooltipBorder,
                        fontSize: 12,
                      }}
                    />
                    <Legend wrapperStyle={{ fontSize: 12 }} />
                    <Line
                      yAxisId="counts"
                      type="monotone"
                      dataKey="itemsViewed"
                      name="GA4 Items Viewed"
                      stroke="#2563eb"
                      strokeWidth={2}
                      dot={{ r: 4 }}
                      connectNulls={false}
                      isAnimationActive={false}
                    />
                    <Line
                      yAxisId="counts"
                      type="monotone"
                      dataKey="itemsAddedToCart"
                      name="GA4 Add to Cart"
                      stroke="#7c3aed"
                      strokeWidth={2}
                      dot={{ r: 4 }}
                      connectNulls={false}
                      isAnimationActive={false}
                    />
                    {currencyCompatible && (
                      <Line
                        yAxisId="revenue"
                        type="monotone"
                        dataKey="itemRevenue"
                        name={`GA4 Item Revenue (${ga4Currency})`}
                        stroke="#15803d"
                        strokeWidth={2}
                        dot={{ r: 4 }}
                        connectNulls={false}
                        isAnimationActive={false}
                      />
                    )}
                  </LineChart>
                </ResponsiveContainer>
              </Box>
            )}
          </Stack>
        </Paper>
      )}

      {/* 3. Paid Shopping (Google Ads) Daily Trend */}
      {capabilities.channels.hasAds && performance.ads && (
        <Paper
          withBorder
          p="md"
          role="region"
          aria-label="Paid Shopping Google Ads daily trend"
        >
          <Stack gap="sm">
            <Group
              justify="space-between"
              align="flex-start"
              wrap="wrap"
              gap="xs"
            >
              <div>
                <Group gap="xs" wrap="wrap">
                  <Title order={3} size="h4">
                    Paid Shopping (Google Ads) Daily Trend
                  </Title>
                  <SemanticPill
                    tone={
                      formatAvailabilityStateLabel(
                        performance.ads.availability.state,
                      ).tone
                    }
                  >
                    {formatObservedWindowNote(adsObservedDays)}
                  </SemanticPill>
                  {!adsCurrencyCompatible && (
                    <SemanticPill tone="warn">
                      Paid Shopping Monetary Values Withheld (Currency Mismatch)
                    </SemanticPill>
                  )}
                </Group>
                <Text size="xs" c="dimmed">
                  Shopping SKU/day grain ({adsCurrency}
                  {performance.ads.time_zone
                    ? ` · ${performance.ads.time_zone}`
                    : ""}
                  ). Campaign-level residual spend is excluded. Days without
                  recorded observations remain blank, not zero.
                </Text>
              </div>
              <Button
                size="compact-xs"
                variant="default"
                aria-pressed={showAdsTable}
                leftSection={
                  showAdsTable ? (
                    <LineChartIcon size={13} />
                  ) : (
                    <TableIcon size={13} />
                  )
                }
                onClick={() => setShowAdsTable((v) => !v)}
              >
                {showAdsTable ? "Show Chart" : "Show Data Table"}
              </Button>
            </Group>

            {adsObservedDays === 0 ? (
              <Text size="xs" c="dimmed">
                {performance.ads.availability.note ||
                  "No Google Ads Shopping daily observations recorded in this window."}
              </Text>
            ) : showAdsTable ? (
              <Box
                tabIndex={0}
                role="region"
                aria-label="Google Ads daily trend data table"
                style={{ overflowX: "auto" }}
              >
                <Table striped verticalSpacing="xs" horizontalSpacing="sm">
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Date</Table.Th>
                      <Table.Th ta="right">Impressions</Table.Th>
                      <Table.Th ta="right">Clicks</Table.Th>
                      <Table.Th ta="right">Spend ({adsCurrency})</Table.Th>
                      <Table.Th ta="right">Conversions</Table.Th>
                      <Table.Th ta="right">
                        Ads Attributed Conv. Value ({adsCurrency})
                      </Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {performance.ads.daily_trend.map((pt) => (
                      <Table.Tr key={pt.report_date}>
                        <Table.Td className="pip-tabular">
                          {pt.report_date}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {formatAnalyticalValue(pt.impressions, "count")}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {formatAnalyticalValue(pt.clicks, "count")}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {adsCurrencyCompatible
                            ? formatAnalyticalValue(
                                pt.cost,
                                "currency",
                                adsCurrency,
                                true,
                              )
                            : "Withheld"}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {formatAnalyticalValue(pt.conversions, "decimal")}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {adsCurrencyCompatible
                            ? formatAnalyticalValue(
                                pt.conversion_value,
                                "currency",
                                adsCurrency,
                                true,
                              )
                            : "Withheld"}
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
                aria-label="Google Ads clicks and spend chart"
              >
                <ResponsiveContainer
                  width="100%"
                  height={240}
                  initialDimension={{ width: 640, height: 240 }}
                >
                  <LineChart
                    data={adsSeries}
                    margin={{ top: 8, right: 16, left: 0, bottom: 4 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
                    <XAxis
                      dataKey="date"
                      tickFormatter={shortDateTick}
                      tick={{ fill: axisColor, fontSize: 11 }}
                    />
                    <YAxis
                      yAxisId="clicks"
                      tick={{ fill: axisColor, fontSize: 11 }}
                      allowDecimals={false}
                    />
                    {adsCurrencyCompatible && (
                      <YAxis
                        yAxisId="cost"
                        orientation="right"
                        tick={{ fill: axisColor, fontSize: 11 }}
                      />
                    )}
                    <Tooltip
                      contentStyle={{
                        backgroundColor: tooltipBg,
                        borderColor: tooltipBorder,
                        fontSize: 12,
                      }}
                    />
                    <Legend wrapperStyle={{ fontSize: 12 }} />
                    <Line
                      yAxisId="clicks"
                      type="monotone"
                      dataKey="clicks"
                      name="Ads Clicks"
                      stroke="#d97706"
                      strokeWidth={2}
                      dot={{ r: 4 }}
                      connectNulls={false}
                      isAnimationActive={false}
                    />
                    {adsCurrencyCompatible && (
                      <Line
                        yAxisId="cost"
                        type="monotone"
                        dataKey="cost"
                        name={`Ads Spend (${adsCurrency})`}
                        stroke="#dc2626"
                        strokeWidth={2}
                        dot={{ r: 4 }}
                        connectNulls={false}
                        isAnimationActive={false}
                      />
                    )}
                  </LineChart>
                </ResponsiveContainer>
              </Box>
            )}
          </Stack>
        </Paper>
      )}
    </Stack>
  );
}
