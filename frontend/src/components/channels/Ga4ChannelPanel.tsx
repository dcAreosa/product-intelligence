import {
  Alert,
  Anchor,
  Box,
  Button,
  Collapse,
  Group,
  Paper,
  SegmentedControl,
  Select,
  SimpleGrid,
  Stack,
  Table,
  Text,
  TextInput,
  Tooltip,
  UnstyledButton,
  useComputedColorScheme,
} from "@mantine/core";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Search,
  ShieldAlert,
  X,
} from "lucide-react";
import { Suspense, lazy, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import type {
  AnalyticsSummary,
  AttributionStatus,
  ProductSortField as Ga4ProductSortField,
  SortDirection,
} from "../../api/analytics";
import {
  decodeHtmlEntities,
  formatAnalyticalValue,
} from "../../domain/analyticalFormat";
import { translateApiError } from "../../query/errorTranslation";
import {
  useGa4DailyQuery,
  useGa4ImportsQuery,
  useGa4ItemsQuery,
  useGa4ProductsQuery,
} from "../../query/useChannelQueries";
import type { ChannelView } from "../../routing/urlState";
import { getSemanticToneColors } from "../../theme/pipTheme";
import { AnalyticalState } from "../analytical/AnalyticalState";
import { SemanticPill } from "../analytical/SemanticPill";
import { ProductPaginationBar } from "../products/ProductPaginationBar";
import {
  AttributionCompositionBar,
  type CompositionSegment,
} from "./AttributionCompositionBar";

const LazyChannelTrendChart = lazy(() => import("./ChannelTrendChart"));

const GA4_STATUS_META: Record<
  AttributionStatus,
  { label: string; tone: "ok" | "warn" | "danger" | "neutral" }
> = {
  matched: { label: "Matched", tone: "ok" },
  ambiguous: { label: "Ambiguous SKU", tone: "warn" },
  unmatched: { label: "Unmatched", tone: "warn" },
  invalid: { label: "Invalid ID", tone: "danger" },
};

const VALID_GA4_SORTS = new Set<Ga4ProductSortField>([
  "items_viewed",
  "items_added_to_cart",
  "items_purchased",
  "item_revenue",
  "title",
]);
const VALID_GA4_STATUSES = new Set<AttributionStatus>([
  "matched",
  "unmatched",
  "ambiguous",
  "invalid",
]);

function SortButton({
  label,
  active,
  dir,
  align = "right",
  onClick,
}: {
  label: string;
  active: boolean;
  dir: SortDirection;
  align?: "left" | "right";
  onClick: () => void;
}) {
  return (
    <UnstyledButton
      onClick={onClick}
      aria-label={`Sort by ${label}`}
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 4,
        fontWeight: 700,
        fontSize: "0.75rem",
        justifyContent: align === "right" ? "flex-end" : "flex-start",
        width: "100%",
        whiteSpace: "nowrap",
      }}
    >
      <span>{label}</span>
      {active ? (
        dir === "asc" ? (
          <ArrowUp size={12} aria-hidden="true" />
        ) : (
          <ArrowDown size={12} aria-hidden="true" />
        )
      ) : (
        <ArrowUpDown size={12} style={{ opacity: 0.45 }} aria-hidden="true" />
      )}
    </UnstyledButton>
  );
}

export interface Ga4ChannelPanelProps {
  propertyCode: string;
  catalogCurrency: string | null;
  dateFrom: string;
  dateTo: string;
  summary: AnalyticsSummary | undefined;
  summaryLoading: boolean;
  summaryError: ReturnType<typeof translateApiError> | null;
  onRetrySummary: () => void;
  view: ChannelView;
  matchFilter: string | null;
  searchQuery: string;
  sortField: string | null;
  sortDir: SortDirection;
  page: number;
  pageSize: number;
  returnTo: string;
  buildDetailHref: (canonicalId: number) => string;
  buildProductsSearchHref: (q: string) => string;
  buildCohortHref: (canonicalId: number) => string;
  onUpdateState: (
    patch: {
      channelView?: ChannelView;
      matchStatus?: string | null;
      q?: string;
      channelSort?: string | null;
      sortDir?: SortDirection;
      page?: number;
      pageSize?: number;
    },
    options?: { replace?: boolean },
  ) => void;
}

export function Ga4ChannelPanel({
  propertyCode,
  catalogCurrency,
  dateFrom,
  dateTo,
  summary,
  summaryLoading,
  summaryError,
  onRetrySummary,
  view,
  matchFilter,
  searchQuery,
  sortField,
  sortDir,
  page,
  pageSize,
  returnTo,
  buildDetailHref,
  buildProductsSearchHref,
  buildCohortHref,
  onUpdateState,
}: Ga4ChannelPanelProps) {
  const [showTrend, setShowTrend] = useState(false);
  const [showProvenanceNotes, setShowProvenanceNotes] = useState(false);
  const [searchDraft, setSearchDraft] = useState(searchQuery);
  const debounceRef = useRef<number | null>(null);

  useEffect(() => {
    setSearchDraft(searchQuery);
  }, [searchQuery]);

  useEffect(() => {
    return () => {
      if (debounceRef.current !== null) {
        window.clearTimeout(debounceRef.current);
      }
    };
  }, []);

  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";
  const linkColor = dark ? "#93c5fd" : "#1d4ed8";
  const warnColors = getSemanticToneColors("warn", dark);

  const activeStatus: AttributionStatus | "" =
    matchFilter && VALID_GA4_STATUSES.has(matchFilter as AttributionStatus)
      ? (matchFilter as AttributionStatus)
      : "";

  const productSortBy: Ga4ProductSortField =
    sortField && VALID_GA4_SORTS.has(sortField as Ga4ProductSortField)
      ? (sortField as Ga4ProductSortField)
      : "item_revenue";

  const productsQuery = useGa4ProductsQuery({
    propertyCode,
    dateFrom,
    dateTo,
    q: searchQuery,
    sortBy: productSortBy,
    sortDir,
    page,
    pageSize,
    enabled: view === "products",
  });

  const itemsQuery = useGa4ItemsQuery({
    propertyCode,
    dateFrom,
    dateTo,
    status: activeStatus,
    itemId: searchQuery,
    page,
    pageSize,
    enabled: view === "observations",
  });

  const dailyQuery = useGa4DailyQuery({
    propertyCode,
    dateFrom,
    dateTo,
    enabled: showTrend,
  });

  const importsQuery = useGa4ImportsQuery(propertyCode, showProvenanceNotes);

  const handleSearchChange = (val: string) => {
    setSearchDraft(val);
    if (debounceRef.current !== null) window.clearTimeout(debounceRef.current);
    const trimmed = val.trim();
    debounceRef.current = window.setTimeout(() => {
      debounceRef.current = null;
      if (trimmed !== searchQuery) {
        onUpdateState({ q: trimmed, page: 1 }, { replace: true });
      }
    }, 300);
  };

  const handleSort = (field: Ga4ProductSortField) => {
    if (productSortBy === field) {
      onUpdateState({
        channelSort: field,
        sortDir: sortDir === "desc" ? "asc" : "desc",
        page: 1,
      });
    } else {
      onUpdateState({
        channelSort: field,
        sortDir: field === "title" ? "asc" : "desc",
        page: 1,
      });
    }
  };

  const isLegacyProperty = summary?.lifecycle_status === "legacy";
  const currencyMismatch = Boolean(
    summary &&
    catalogCurrency &&
    summary.currency_code.toUpperCase() !== catalogCurrency.toUpperCase(),
  );

  const materialWarnings = useMemo(() => {
    if (!summary) return [];
    const list: string[] = [];
    if (isLegacyProperty) {
      list.push(
        `Legacy GA4 property (${summary.display_name}) selected explicitly — isolated from preferred active property metrics.`,
      );
    }
    if (currencyMismatch && catalogCurrency) {
      list.push(
        `Property currency (${summary.currency_code}) differs from catalog currency (${catalogCurrency}). GA4 item revenue is displayed strictly in ${summary.currency_code} and must not be merged with ${catalogCurrency} catalog prices.`,
      );
    }
    const qw = summary.quality_warnings;
    if (qw.has_sampling) list.push("GA4 response is sampled.");
    if (qw.subject_to_thresholding)
      list.push("GA4 response is subject to privacy thresholding.");
    if (qw.data_loss_from_other_row)
      list.push("GA4 truncated rows into an (other) bucket.");
    if (qw.zero_purchases_in_window)
      list.push("Zero GA4 item purchases recorded in this window.");
    for (const notice of qw.measurement_notices ?? []) {
      if (notice && !list.includes(notice)) list.push(notice);
    }
    return list;
  }, [summary, isLegacyProperty, currencyMismatch, catalogCurrency]);

  const compositionSegments = useMemo<CompositionSegment[]>(() => {
    if (!summary) return [];
    const totalRows = Math.max(0, summary.total_fact_rows);
    const pct = (n: number) => (totalRows > 0 ? (n / totalRows) * 100 : null);
    return [
      {
        key: "matched",
        label: "Matched",
        value: summary.matched_fact_rows,
        formattedValue: `${formatAnalyticalValue(summary.matched_fact_rows, "count")} rows`,
        sharePercent: pct(summary.matched_fact_rows),
        tone: "ok",
        active: view === "observations" && activeStatus === "matched",
        onSelectFilter: () =>
          onUpdateState({
            channelView: "observations",
            matchStatus:
              view === "observations" && activeStatus === "matched"
                ? null
                : "matched",
            page: 1,
          }),
      },
      {
        key: "ambiguous",
        label: "Ambiguous SKU",
        value: summary.ambiguous_fact_rows,
        formattedValue: `${formatAnalyticalValue(summary.ambiguous_fact_rows, "count")} rows`,
        sharePercent: pct(summary.ambiguous_fact_rows),
        tone: "warn",
        active: view === "observations" && activeStatus === "ambiguous",
        onSelectFilter: () =>
          onUpdateState({
            channelView: "observations",
            matchStatus:
              view === "observations" && activeStatus === "ambiguous"
                ? null
                : "ambiguous",
            page: 1,
          }),
      },
      {
        key: "unmatched",
        label: "Unmatched",
        value: summary.unmatched_fact_rows,
        formattedValue: `${formatAnalyticalValue(summary.unmatched_fact_rows, "count")} rows`,
        sharePercent: pct(summary.unmatched_fact_rows),
        tone: "neutral",
        active: view === "observations" && activeStatus === "unmatched",
        onSelectFilter: () =>
          onUpdateState({
            channelView: "observations",
            matchStatus:
              view === "observations" && activeStatus === "unmatched"
                ? null
                : "unmatched",
            page: 1,
          }),
      },
      ...(summary.invalid_fact_rows > 0
        ? [
            {
              key: "invalid",
              label: "Invalid ID",
              value: summary.invalid_fact_rows,
              formattedValue: `${formatAnalyticalValue(summary.invalid_fact_rows, "count")} rows`,
              sharePercent: pct(summary.invalid_fact_rows),
              tone: "danger" as const,
              active: view === "observations" && activeStatus === "invalid",
              onSelectFilter: () =>
                onUpdateState({
                  channelView: "observations",
                  matchStatus:
                    view === "observations" && activeStatus === "invalid"
                      ? null
                      : "invalid",
                  page: 1,
                }),
            },
          ]
        : []),
    ];
  }, [summary, view, activeStatus, onUpdateState]);

  if (summaryError) {
    return (
      <AnalyticalState
        kind={
          summaryError.kind === "unauthorized" ||
          summaryError.kind === "forbidden"
            ? "unauthorized"
            : "error"
        }
        title="Unable to load GA4 property summary"
        error={summaryError}
        actionLabel="Retry GA4 summary"
        onAction={onRetrySummary}
      />
    );
  }

  if (summaryLoading && !summary) {
    return (
      <AnalyticalState
        kind="loading"
        title="Loading GA4 behavioral observations…"
        description="Fetching property-isolated item views, purchases, and attribution coverage."
      />
    );
  }

  const currency = summary?.currency_code ?? "EUR";
  const activeListError =
    view === "products"
      ? productsQuery.isError
        ? translateApiError(productsQuery.error)
        : null
      : itemsQuery.isError
        ? translateApiError(itemsQuery.error)
        : null;

  return (
    <Stack gap="sm">
      {/* Material Property/Currency/Quality Warning (only when applicable) */}
      {materialWarnings.length > 0 && (
        <Alert
          role="status"
          py="xs"
          px="sm"
          icon={<ShieldAlert size={15} />}
          title={
            currencyMismatch
              ? `Currency mismatch (${currency} property vs ${catalogCurrency} catalog)`
              : isLegacyProperty
                ? "Legacy GA4 property active"
                : "GA4 property quality notice"
          }
          styles={{
            root: {
              backgroundColor: warnColors.bg,
              border: `1px solid ${warnColors.bd}`,
            },
            title: { color: warnColors.fg, fontSize: "0.75rem" },
            message: { color: warnColors.fg },
            icon: { color: warnColors.fg },
          }}
        >
          <Stack gap={2}>
            {materialWarnings.slice(0, 3).map((w) => (
              <Text key={w} size="xs" style={{ color: warnColors.fg }}>
                • {w}
              </Text>
            ))}
          </Stack>
        </Alert>
      )}

      {/* 1. Main Channel Observations (Compact 4-KPI Strip) */}
      {summary && (
        <SimpleGrid cols={{ base: 2, sm: 4 }} spacing="xs">
          <Paper withBorder p="xs">
            <Text size="xs" c="dimmed">
              Reported Items Viewed
            </Text>
            <Text size="lg" fw={700} className="pip-tabular">
              {formatAnalyticalValue(
                summary.reported_totals.items_viewed,
                "count",
              )}
            </Text>
            <Text size="xs" c="dimmed" className="pip-tabular">
              {formatAnalyticalValue(
                summary.attributed_totals.items_viewed,
                "count",
              )}{" "}
              attributed (
              {summary.attributed_view_coverage !== null
                ? `${(summary.attributed_view_coverage * 100).toFixed(1)}%`
                : "—"}
              )
            </Text>
          </Paper>

          <Paper withBorder p="xs">
            <Text size="xs" c="dimmed">
              Items Added to Cart
            </Text>
            <Text size="lg" fw={700} className="pip-tabular">
              {formatAnalyticalValue(
                summary.reported_totals.items_added_to_cart,
                "count",
              )}
            </Text>
            <Text size="xs" c="dimmed" className="pip-tabular">
              {formatAnalyticalValue(
                summary.attributed_totals.items_added_to_cart,
                "count",
              )}{" "}
              attributed
            </Text>
          </Paper>

          <Paper withBorder p="xs">
            <Text size="xs" c="dimmed">
              GA4 Items Purchased
            </Text>
            <Text size="lg" fw={700} className="pip-tabular">
              {formatAnalyticalValue(
                summary.reported_totals.items_purchased,
                "count",
              )}
            </Text>
            <Text size="xs" c="dimmed">
              Event-based (not WooCommerce orders)
            </Text>
          </Paper>

          <Paper withBorder p="xs">
            <Text size="xs" c="dimmed">
              GA4 Item Revenue ({currency})
            </Text>
            <Text size="lg" fw={700} className="pip-tabular">
              {formatAnalyticalValue(
                summary.reported_totals.item_revenue,
                "currency",
                currency,
              )}
            </Text>
            <Text size="xs" c="dimmed" className="pip-tabular">
              {formatAnalyticalValue(
                summary.attributed_totals.item_revenue,
                "currency",
                currency,
              )}{" "}
              attributed
            </Text>
          </Paper>
        </SimpleGrid>
      )}

      {/* 2. Attribution Coverage Bar */}
      {summary && (
        <AttributionCompositionBar
          title="GA4 Item Attribution Coverage"
          subtitle={`${summary.display_name} · ${summary.time_zone} · click a bucket to inspect item rows`}
          segments={compositionSegments}
          ariaLabel="GA4 item attribution coverage"
        />
      )}

      {/* 2b. Property-Scoped Supplementary Classification Breakdown (independent of attribution) */}
      {summary?.supplementary_classification &&
        summary.supplementary_classification.configured_rules_count > 0 && (
          <Paper withBorder px="sm" py="xs" radius="sm">
            <Group justify="space-between" align="center" wrap="wrap" gap="xs">
              <Group gap="xs" wrap="wrap">
                <SemanticPill tone="neutral">
                  Supplementary Add-ons (
                  {summary.supplementary_classification.distinct_item_ids} IDs)
                </SemanticPill>
                <Text size="xs" className="pip-tabular">
                  <strong>
                    {formatAnalyticalValue(
                      summary.supplementary_classification.totals.item_revenue,
                      "currency",
                      currency,
                    )}
                  </strong>{" "}
                  ·{" "}
                  {formatAnalyticalValue(
                    summary.supplementary_classification.totals
                      .items_added_to_cart,
                    "count",
                  )}{" "}
                  ATC ·{" "}
                  {formatAnalyticalValue(
                    summary.supplementary_classification.totals.items_purchased,
                    "count",
                  )}{" "}
                  purch ({summary.supplementary_classification.fact_rows} rows)
                </Text>
              </Group>
              <Text size="xs" c="dimmed">
                Unclassified unmatched:{" "}
                <strong>
                  {
                    summary.supplementary_classification
                      .unclassified_unmatched_distinct_item_ids
                  }{" "}
                  IDs
                </strong>{" "}
                (
                {formatAnalyticalValue(
                  summary.supplementary_classification
                    .unclassified_unmatched_totals.item_revenue,
                  "currency",
                  currency,
                )}
                ) · Supplementary metrics remain unallocated to parent products
              </Text>
            </Group>
          </Paper>
        )}

      {/* 3. Exploration Controls */}
      <Paper withBorder px="sm" py="xs">
        <Group justify="space-between" align="center" wrap="wrap" gap="xs">
          <Group gap="xs" wrap="wrap" align="center">
            <SegmentedControl
              size="xs"
              aria-label="GA4 investigation view"
              value={view}
              onChange={(val) =>
                onUpdateState({
                  channelView: val as ChannelView,
                  channelSort: null,
                  page: 1,
                })
              }
              data={[
                { label: "Ranked Products", value: "products" },
                { label: "Item Attribution Rows", value: "observations" },
              ]}
            />

            <TextInput
              aria-label={
                view === "products"
                  ? "Search GA4 ranked products"
                  : "Filter GA4 item rows by item_id"
              }
              placeholder={
                view === "products"
                  ? "Search product title or SKU…"
                  : "Filter exact item_id (e.g. SSD)…"
              }
              size="xs"
              w={{ base: "100%", sm: 230 }}
              value={searchDraft}
              onChange={(e) => handleSearchChange(e.currentTarget.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  if (debounceRef.current !== null) {
                    window.clearTimeout(debounceRef.current);
                    debounceRef.current = null;
                  }
                  onUpdateState(
                    { q: searchDraft.trim(), page: 1 },
                    { replace: true },
                  );
                }
              }}
              leftSection={<Search size={13} />}
              rightSection={
                searchDraft ? (
                  <Button
                    size="compact-xs"
                    variant="subtle"
                    p={2}
                    aria-label="Clear GA4 search"
                    onClick={() => {
                      setSearchDraft("");
                      onUpdateState({ q: "", page: 1 }, { replace: true });
                    }}
                  >
                    <X size={12} />
                  </Button>
                ) : null
              }
            />

            {view === "observations" && (
              <Select
                aria-label="Filter by GA4 attribution status"
                size="xs"
                w={180}
                clearable
                placeholder="All statuses"
                value={activeStatus || null}
                onChange={(val) =>
                  onUpdateState({ matchStatus: val ?? null, page: 1 })
                }
                data={Object.entries(GA4_STATUS_META).map(([key, meta]) => ({
                  value: key,
                  label: meta.label,
                }))}
              />
            )}
          </Group>

          <Group gap="xs" wrap="nowrap">
            <Button
              size="compact-xs"
              variant="default"
              aria-expanded={showTrend}
              rightSection={
                showTrend ? <ChevronUp size={12} /> : <ChevronDown size={12} />
              }
              onClick={() => setShowTrend((v) => !v)}
            >
              Daily trend
            </Button>
            <Button
              size="compact-xs"
              variant="subtle"
              aria-expanded={showProvenanceNotes}
              rightSection={
                showProvenanceNotes ? (
                  <ChevronUp size={12} />
                ) : (
                  <ChevronDown size={12} />
                )
              }
              onClick={() => setShowProvenanceNotes((v) => !v)}
            >
              Grain &amp; imports
            </Button>
          </Group>
        </Group>
      </Paper>

      {/* Collapsible Lazy Daily Trend */}
      <Collapse in={showTrend}>
        {showTrend &&
          (dailyQuery.isPending ? (
            <AnalyticalState kind="loading" title="Loading GA4 daily trend…" />
          ) : dailyQuery.data ? (
            <Suspense
              fallback={
                <AnalyticalState
                  kind="loading"
                  title="Loading GA4 trend chart…"
                />
              }
            >
              <LazyChannelTrendChart
                kind="ga4"
                dateFrom={dateFrom}
                dateTo={dateTo}
                points={dailyQuery.data.points}
                currencyCode={dailyQuery.data.currency_code}
                timeZoneLabel={summary?.time_zone}
              />
            </Suspense>
          ) : null)}
      </Collapse>

      {/* Collapsible Grain & Import Runs */}
      <Collapse in={showProvenanceNotes}>
        <Paper withBorder p="sm">
          <Stack gap="xs">
            <Text size="xs" c="dimmed">
              <strong>Revenue &amp; attribution semantics:</strong> GA4 metrics
              are event-based ecommerce analytics isolated to property{" "}
              <strong>{propertyCode}</strong> ({currency}). They are not
              authoritative WooCommerce order totals, and duplicate-SKU
              collisions are excluded from attributed product totals.
            </Text>
            {importsQuery.data && importsQuery.data.items.length > 0 && (
              <Box style={{ overflowX: "auto" }}>
                <Table verticalSpacing={4} horizontalSpacing="xs">
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Import Run</Table.Th>
                      <Table.Th>Window</Table.Th>
                      <Table.Th>Currency</Table.Th>
                      <Table.Th>Status</Table.Th>
                      <Table.Th ta="right">Rows</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {importsQuery.data.items.slice(0, 5).map((run) => (
                      <Table.Tr key={run.id}>
                        <Table.Td className="pip-tabular">#{run.id}</Table.Td>
                        <Table.Td className="pip-tabular">
                          {run.date_start} → {run.date_end}
                        </Table.Td>
                        <Table.Td>{run.currency_code}</Table.Td>
                        <Table.Td>
                          <SemanticPill
                            tone={
                              run.status === "succeeded"
                                ? "ok"
                                : run.status === "failed"
                                  ? "danger"
                                  : "neutral"
                            }
                          >
                            {run.status}
                          </SemanticPill>
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {formatAnalyticalValue(run.records_total, "count")}
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Box>
            )}
          </Stack>
        </Paper>
      </Collapse>

      {/* 4. Primary Investigation Tables & Mobile Cards */}
      {activeListError ? (
        <AnalyticalState
          kind="error"
          title="Unable to load GA4 records"
          error={activeListError}
          actionLabel="Retry"
          onAction={() =>
            void (view === "products"
              ? productsQuery.refetch()
              : itemsQuery.refetch())
          }
        />
      ) : view === "products" ? (
        productsQuery.isPending ? (
          <AnalyticalState
            kind="loading"
            title="Loading GA4 ranked products…"
          />
        ) : !productsQuery.data || productsQuery.data.items.length === 0 ? (
          <AnalyticalState
            kind="empty"
            title="No attributed GA4 products in this window"
            description="No catalog-matched GA4 product observations were recorded for this property and filter."
          />
        ) : (
          <Stack gap="xs">
            <Paper withBorder p="xs" visibleFrom="sm">
              <Box
                tabIndex={0}
                role="region"
                aria-label="GA4 ranked products table"
                style={{ overflowX: "auto" }}
              >
                <Table striped highlightOnHover verticalSpacing="xs">
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th
                        aria-sort={
                          productSortBy === "title"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortButton
                          label="Product"
                          active={productSortBy === "title"}
                          dir={sortDir}
                          align="left"
                          onClick={() => handleSort("title")}
                        />
                      </Table.Th>
                      <Table.Th
                        ta="right"
                        aria-sort={
                          productSortBy === "items_viewed"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortButton
                          label="Items Viewed"
                          active={productSortBy === "items_viewed"}
                          dir={sortDir}
                          onClick={() => handleSort("items_viewed")}
                        />
                      </Table.Th>
                      <Table.Th
                        ta="right"
                        aria-sort={
                          productSortBy === "items_added_to_cart"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortButton
                          label="Add to Cart"
                          active={productSortBy === "items_added_to_cart"}
                          dir={sortDir}
                          onClick={() => handleSort("items_added_to_cart")}
                        />
                      </Table.Th>
                      <Table.Th
                        ta="right"
                        aria-sort={
                          productSortBy === "items_purchased"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortButton
                          label="Purchased"
                          active={productSortBy === "items_purchased"}
                          dir={sortDir}
                          onClick={() => handleSort("items_purchased")}
                        />
                      </Table.Th>
                      <Table.Th
                        ta="right"
                        aria-sort={
                          productSortBy === "item_revenue"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortButton
                          label={`GA4 Item Revenue (${productsQuery.data.currency_code})`}
                          active={productSortBy === "item_revenue"}
                          dir={sortDir}
                          onClick={() => handleSort("item_revenue")}
                        />
                      </Table.Th>
                      <Table.Th ta="right">Next Action</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {productsQuery.data.items.map((row) => (
                      <Table.Tr key={row.canonical_product_id}>
                        <Table.Td miw={220}>
                          <Anchor
                            component={Link}
                            to={buildDetailHref(row.canonical_product_id)}
                            state={{
                              returnTo,
                              returnLabel: "Channels (GA4)",
                            }}
                            size="xs"
                            fw={600}
                            style={{ color: linkColor }}
                          >
                            {decodeHtmlEntities(row.canonical_title)}
                          </Anchor>
                          <Text size="xs" ff="monospace" c="dimmed">
                            {row.matched_skus.join(", ") || "NO-SKU"} ·
                            Canonical #{row.canonical_product_id}
                          </Text>
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          <Text size="xs" fw={600}>
                            {formatAnalyticalValue(row.items_viewed, "count")}
                          </Text>
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          <Text size="xs">
                            {formatAnalyticalValue(
                              row.items_added_to_cart,
                              "count",
                            )}
                          </Text>
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          <Text size="xs">
                            {formatAnalyticalValue(
                              row.items_purchased,
                              "count",
                            )}
                          </Text>
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          <Text size="xs" fw={600}>
                            {formatAnalyticalValue(
                              row.item_revenue,
                              "currency",
                              productsQuery.data.currency_code,
                            )}
                          </Text>
                        </Table.Td>
                        <Table.Td ta="right">
                          <Button
                            component={Link}
                            to={buildCohortHref(row.canonical_product_id)}
                            state={{
                              returnTo,
                              returnLabel: "Channels (GA4)",
                            }}
                            size="compact-xs"
                            variant="subtle"
                          >
                            Cohort
                          </Button>
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Box>
            </Paper>

            {/* Mobile GA4 Ranked Products Cards */}
            <Stack
              gap="xs"
              hiddenFrom="sm"
              aria-label="GA4 ranked products list"
            >
              {productsQuery.data.items.map((row) => (
                <Paper key={row.canonical_product_id} withBorder p="xs">
                  <Stack gap={4}>
                    <Anchor
                      component={Link}
                      to={buildDetailHref(row.canonical_product_id)}
                      state={{ returnTo, returnLabel: "Channels (GA4)" }}
                      size="xs"
                      fw={700}
                      style={{ color: linkColor }}
                    >
                      {decodeHtmlEntities(row.canonical_title)}
                    </Anchor>
                    <Group justify="space-between" gap="xs">
                      <Text size="xs" className="pip-tabular">
                        {formatAnalyticalValue(row.items_viewed, "count")} views
                        · {formatAnalyticalValue(row.items_purchased, "count")}{" "}
                        purch
                      </Text>
                      <Text size="xs" fw={700} className="pip-tabular">
                        {formatAnalyticalValue(
                          row.item_revenue,
                          "currency",
                          productsQuery.data.currency_code,
                        )}
                      </Text>
                    </Group>
                  </Stack>
                </Paper>
              ))}
            </Stack>

            <ProductPaginationBar
              page={productsQuery.data.page}
              pageSize={productsQuery.data.page_size}
              total={productsQuery.data.total}
              totalPages={productsQuery.data.total_pages}
              disabled={productsQuery.isFetching}
              onPageChange={(nextPage) => onUpdateState({ page: nextPage })}
              onPageSizeChange={(nextSize) =>
                onUpdateState({ pageSize: nextSize, page: 1 })
              }
            />
          </Stack>
        )
      ) : itemsQuery.isPending ? (
        <AnalyticalState
          kind="loading"
          title="Loading GA4 item attribution rows…"
        />
      ) : !itemsQuery.data || itemsQuery.data.items.length === 0 ? (
        <AnalyticalState
          kind="empty"
          title="No matching GA4 item rows"
          description="No GA4 daily item rows matched your active attribution status or item_id filter."
          actionLabel={
            activeStatus || searchQuery ? "Clear filters" : undefined
          }
          onAction={
            activeStatus || searchQuery
              ? () => onUpdateState({ matchStatus: null, q: "", page: 1 })
              : undefined
          }
        />
      ) : (
        <Stack gap="xs">
          <Paper withBorder p="xs" visibleFrom="sm">
            <Box
              tabIndex={0}
              role="region"
              aria-label="GA4 item attribution table"
              style={{ overflowX: "auto" }}
            >
              <Table striped highlightOnHover verticalSpacing="xs">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Date</Table.Th>
                    <Table.Th>GA4 Item ID</Table.Th>
                    <Table.Th>Attribution</Table.Th>
                    <Table.Th ta="right">Views</Table.Th>
                    <Table.Th ta="right">Purchased</Table.Th>
                    <Table.Th ta="right">
                      Revenue ({itemsQuery.data.currency_code})
                    </Table.Th>
                    <Table.Th ta="right">Next Action</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {itemsQuery.data.items.map((row) => {
                    const meta = GA4_STATUS_META[row.attribution_status];
                    return (
                      <Table.Tr key={row.id}>
                        <Table.Td className="pip-tabular">
                          {row.report_date}
                        </Table.Td>
                        <Table.Td>
                          <Text size="xs" ff="monospace" fw={600}>
                            {row.item_id}
                          </Text>
                          {row.canonical_title ? (
                            <Text size="xs" c="dimmed" truncate="end" maw={240}>
                              {decodeHtmlEntities(row.canonical_title)}
                            </Text>
                          ) : (
                            <Text size="xs" c="dimmed" truncate="end" maw={260}>
                              {row.attribution_explanation}
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          <Tooltip
                            label={row.attribution_explanation}
                            multiline
                            w={280}
                          >
                            <span>
                              <SemanticPill tone={meta.tone}>
                                {meta.label}
                              </SemanticPill>
                            </span>
                          </Tooltip>
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {formatAnalyticalValue(row.items_viewed, "count")}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {formatAnalyticalValue(row.items_purchased, "count")}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          {formatAnalyticalValue(
                            row.item_revenue,
                            "currency",
                            row.currency_code,
                          )}
                        </Table.Td>
                        <Table.Td ta="right">
                          {row.canonical_product_id !== null &&
                          row.attribution_status === "matched" ? (
                            <Button
                              component={Link}
                              to={buildDetailHref(row.canonical_product_id)}
                              state={{
                                returnTo,
                                returnLabel: "Channels (GA4)",
                              }}
                              size="compact-xs"
                              variant="subtle"
                              rightSection={<ExternalLink size={11} />}
                            >
                              Inspect Product
                            </Button>
                          ) : (
                            <Button
                              component={Link}
                              to={buildProductsSearchHref(row.item_id)}
                              state={{
                                returnTo,
                                returnLabel: "Channels (GA4)",
                              }}
                              size="compact-xs"
                              variant="subtle"
                            >
                              Search &apos;{row.item_id}&apos;
                            </Button>
                          )}
                        </Table.Td>
                      </Table.Tr>
                    );
                  })}
                </Table.Tbody>
              </Table>
            </Box>
          </Paper>

          {/* Mobile GA4 Item Attribution Cards */}
          <Stack
            gap="xs"
            hiddenFrom="sm"
            aria-label="GA4 item attribution list"
          >
            {itemsQuery.data.items.map((row) => {
              const meta = GA4_STATUS_META[row.attribution_status];
              return (
                <Paper key={row.id} withBorder p="xs">
                  <Stack gap={4}>
                    <Group justify="space-between" gap="xs">
                      <Text size="xs" ff="monospace" fw={700}>
                        {row.item_id}
                      </Text>
                      <SemanticPill tone={meta.tone}>{meta.label}</SemanticPill>
                    </Group>
                    <Group justify="space-between" gap="xs">
                      <Text size="xs" className="pip-tabular">
                        {formatAnalyticalValue(row.items_viewed, "count")} views
                        ·{" "}
                        {formatAnalyticalValue(
                          row.item_revenue,
                          "currency",
                          row.currency_code,
                        )}
                      </Text>
                      {row.canonical_product_id !== null &&
                      row.attribution_status === "matched" ? (
                        <Anchor
                          component={Link}
                          to={buildDetailHref(row.canonical_product_id)}
                          state={{ returnTo, returnLabel: "Channels (GA4)" }}
                          size="xs"
                          fw={600}
                          style={{ color: linkColor }}
                        >
                          Inspect →
                        </Anchor>
                      ) : (
                        <Anchor
                          component={Link}
                          to={buildProductsSearchHref(row.item_id)}
                          state={{ returnTo, returnLabel: "Channels (GA4)" }}
                          size="xs"
                          fw={600}
                          style={{ color: linkColor }}
                        >
                          Search →
                        </Anchor>
                      )}
                    </Group>
                  </Stack>
                </Paper>
              );
            })}
          </Stack>

          <ProductPaginationBar
            page={itemsQuery.data.page}
            pageSize={itemsQuery.data.page_size}
            total={itemsQuery.data.total}
            totalPages={itemsQuery.data.total_pages}
            disabled={itemsQuery.isFetching}
            itemLabel="rows"
            onPageChange={(nextPage) => onUpdateState({ page: nextPage })}
            onPageSizeChange={(nextSize) =>
              onUpdateState({ pageSize: nextSize, page: 1 })
            }
          />
        </Stack>
      )}
    </Stack>
  );
}
