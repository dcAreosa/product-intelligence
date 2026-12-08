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
  X,
} from "lucide-react";
import { Suspense, lazy, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import type {
  GscPageSortField,
  GscProductSortField,
  GscSummary,
  GscUrlClassification,
  SortDirection,
} from "../../api/gsc";
import {
  decodeHtmlEntities,
  formatAnalyticalValue,
} from "../../domain/analyticalFormat";
import { translateApiError } from "../../query/errorTranslation";
import {
  useGscImportsQuery,
  useGscPagesQuery,
  useGscProductsQuery,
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

const GSC_CLASSIFICATION_META: Record<
  GscUrlClassification,
  { label: string; short: string; tone: "ok" | "warn" | "danger" | "neutral" }
> = {
  matched_product: {
    label: "Matched Product",
    short: "Matched",
    tone: "ok",
  },
  unmatched_potential_product: {
    label: "Unmatched Potential Product",
    short: "Unmatched Product URL",
    tone: "warn",
  },
  ambiguous: {
    label: "Ambiguous URL",
    short: "Ambiguous",
    tone: "warn",
  },
  recognized_non_product: {
    label: "Non-Product / Editorial",
    short: "Non-Product",
    tone: "neutral",
  },
  other_unresolved: {
    label: "Other Unresolved",
    short: "Other",
    tone: "neutral",
  },
};

const VALID_PRODUCT_SORTS = new Set<GscProductSortField>([
  "clicks",
  "impressions",
  "ctr",
  "position",
  "title",
]);
const VALID_PAGE_SORTS = new Set<GscPageSortField>([
  "clicks",
  "impressions",
  "ctr",
  "position",
  "url",
]);
const VALID_CLASSIFICATIONS = new Set<GscUrlClassification>([
  "matched_product",
  "unmatched_potential_product",
  "ambiguous",
  "recognized_non_product",
  "other_unresolved",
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

export interface GscChannelPanelProps {
  propertyCode: string;
  dateFrom: string;
  dateTo: string;
  summary: GscSummary | undefined;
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

export function GscChannelPanel({
  propertyCode,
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
}: GscChannelPanelProps) {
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

  const activeClassification: GscUrlClassification | "" =
    matchFilter &&
    VALID_CLASSIFICATIONS.has(matchFilter as GscUrlClassification)
      ? (matchFilter as GscUrlClassification)
      : "";

  const productSortBy: GscProductSortField =
    sortField && VALID_PRODUCT_SORTS.has(sortField as GscProductSortField)
      ? (sortField as GscProductSortField)
      : "clicks";

  const pageSortBy: GscPageSortField =
    sortField && VALID_PAGE_SORTS.has(sortField as GscPageSortField)
      ? (sortField as GscPageSortField)
      : "clicks";

  const productsQuery = useGscProductsQuery({
    propertyCode,
    dateFrom,
    dateTo,
    page,
    pageSize,
    sortBy: productSortBy,
    sortDir,
    q: searchQuery,
    enabled: view === "products",
  });

  const pagesQuery = useGscPagesQuery({
    propertyCode,
    dateFrom,
    dateTo,
    classification: activeClassification,
    page,
    pageSize,
    sortBy: pageSortBy,
    sortDir,
    q: searchQuery,
    enabled: view === "observations",
  });

  const importsQuery = useGscImportsQuery(propertyCode, showProvenanceNotes);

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

  const handleSort = (field: string) => {
    const current = view === "products" ? productSortBy : pageSortBy;
    if (current === field) {
      onUpdateState({
        channelSort: field,
        sortDir: sortDir === "desc" ? "asc" : "desc",
        page: 1,
      });
    } else {
      const defaultDir: SortDirection =
        field === "title" || field === "url" || field === "position"
          ? "asc"
          : "desc";
      onUpdateState({ channelSort: field, sortDir: defaultDir, page: 1 });
    }
  };

  const compositionSegments = useMemo<CompositionSegment[]>(() => {
    if (!summary) return [];
    return summary.classification_breakdown.map((b) => {
      const meta = GSC_CLASSIFICATION_META[b.classification];
      const isSelected =
        view === "observations" && activeClassification === b.classification;
      return {
        key: b.classification,
        label: meta.short,
        value: b.clicks,
        formattedValue: `${formatAnalyticalValue(b.clicks, "count")} clicks (${b.distinct_urls} URLs)`,
        sharePercent: b.click_share !== null ? b.click_share * 100 : null,
        tone: meta.tone,
        active: isSelected,
        filterActionLabel: `Filter GSC pages by ${meta.label}`,
        onSelectFilter: () => {
          onUpdateState({
            channelView: "observations",
            matchStatus: isSelected ? null : b.classification,
            page: 1,
          });
        },
      };
    });
  }, [summary, view, activeClassification, onUpdateState]);

  if (summaryError) {
    return (
      <AnalyticalState
        kind={
          summaryError.kind === "unauthorized" ||
          summaryError.kind === "forbidden"
            ? "unauthorized"
            : "error"
        }
        title="Unable to load Google Search Console summary"
        error={summaryError}
        actionLabel="Retry GSC summary"
        onAction={onRetrySummary}
      />
    );
  }

  if (summaryLoading && !summary) {
    return (
      <AnalyticalState
        kind="loading"
        title="Loading Google Search Console observations…"
        description="Fetching property totals, URL attribution breakdown, and organic rankings."
      />
    );
  }

  const activeListError =
    view === "products"
      ? productsQuery.isError
        ? translateApiError(productsQuery.error)
        : null
      : pagesQuery.isError
        ? translateApiError(pagesQuery.error)
        : null;

  return (
    <Stack gap="sm">
      {/* Incomplete pagination disclosure (material limitation only) */}
      {summary && !summary.quality.pagination_complete && (
        <Alert
          role="status"
          py="xs"
          px="sm"
          title="Partial GSC import pagination"
          styles={{
            root: {
              backgroundColor: warnColors.bg,
              border: `1px solid ${warnColors.bd}`,
            },
            title: { color: warnColors.fg, fontSize: "0.75rem" },
            message: { color: warnColors.fg },
          }}
        >
          <Text size="xs" style={{ color: warnColors.fg }}>
            {summary.quality.completeness_note}
          </Text>
        </Alert>
      )}

      {/* 1. Main Channel Observations (Compact 4-KPI Strip) */}
      {summary && (
        <SimpleGrid cols={{ base: 2, sm: 4 }} spacing="xs">
          <Paper withBorder p="xs">
            <Text size="xs" c="dimmed">
              Reported Organic Clicks
            </Text>
            <Text size="lg" fw={700} className="pip-tabular">
              {formatAnalyticalValue(summary.total_clicks, "count")}
            </Text>
            <Text size="xs" c="dimmed" className="pip-tabular">
              {formatAnalyticalValue(summary.matched_clicks, "count")} matched (
              {summary.matched_click_share !== null
                ? `${(summary.matched_click_share * 100).toFixed(1)}%`
                : "—"}
              )
            </Text>
          </Paper>

          <Paper withBorder p="xs">
            <Text size="xs" c="dimmed">
              Reported Impressions
            </Text>
            <Text size="lg" fw={700} className="pip-tabular">
              {formatAnalyticalValue(summary.total_impressions, "count")}
            </Text>
            <Text size="xs" c="dimmed" className="pip-tabular">
              {summary.distinct_normalized_paths} distinct paths
            </Text>
          </Paper>

          <Paper withBorder p="xs">
            <Text size="xs" c="dimmed">
              Weighted CTR
            </Text>
            <Text size="lg" fw={700} className="pip-tabular">
              {summary.ctr !== null
                ? formatAnalyticalValue(summary.ctr, "ratio")
                : "—"}
            </Text>
            <Text size="xs" c="dimmed">
              Click-weighted property CTR
            </Text>
          </Paper>

          <Paper withBorder p="xs">
            <Text size="xs" c="dimmed">
              Avg Position (Lower is better)
            </Text>
            <Text size="lg" fw={700} className="pip-tabular">
              {summary.avg_position !== null
                ? formatAnalyticalValue(summary.avg_position, "rank")
                : "—"}
            </Text>
            <Text size="xs" c="dimmed">
              Latest data: {summary.quality.latest_data_date ?? "—"}
            </Text>
          </Paper>
        </SimpleGrid>
      )}

      {/* 2. Attribution Composition Bar (Click buckets to filter Page Observations) */}
      {summary && (
        <AttributionCompositionBar
          title="URL Attribution Breakdown (by Clicks)"
          subtitle="Page/day grain · click any bucket to inspect URLs"
          segments={compositionSegments}
          ariaLabel="GSC URL attribution breakdown"
        />
      )}

      {/* 3. Exploration Controls (Sub-view, Search, Classification, Trend Toggle) */}
      <Paper withBorder px="sm" py="xs">
        <Group justify="space-between" align="center" wrap="wrap" gap="xs">
          <Group gap="xs" wrap="wrap" align="center">
            <SegmentedControl
              size="xs"
              aria-label="GSC investigation view"
              value={view}
              onChange={(val) =>
                onUpdateState({
                  channelView: val as ChannelView,
                  channelSort: null,
                  page: 1,
                })
              }
              data={[
                { label: "Attributed Products", value: "products" },
                { label: "Page Observations (URLs)", value: "observations" },
              ]}
            />

            <TextInput
              aria-label={
                view === "products"
                  ? "Search GSC attributed products"
                  : "Search GSC page URLs"
              }
              placeholder={
                view === "products"
                  ? "Filter by title, SKU, or URL…"
                  : "Filter by URL path, SKU, or title…"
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
                    aria-label="Clear GSC search"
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
                aria-label="Filter by URL attribution status"
                size="xs"
                w={210}
                clearable
                placeholder="All URL classifications"
                value={activeClassification || null}
                onChange={(val) =>
                  onUpdateState({ matchStatus: val ?? null, page: 1 })
                }
                data={Object.entries(GSC_CLASSIFICATION_META).map(
                  ([key, meta]) => ({
                    value: key,
                    label: meta.label,
                  }),
                )}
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
      {summary && (
        <Collapse in={showTrend}>
          {showTrend && (
            <Suspense
              fallback={
                <AnalyticalState
                  kind="loading"
                  title="Loading GSC daily trend…"
                />
              }
            >
              <LazyChannelTrendChart
                kind="gsc"
                dateFrom={dateFrom}
                dateTo={dateTo}
                points={summary.daily_trend}
                timeZoneLabel="America/Los_Angeles (Pacific Time)"
              />
            </Suspense>
          )}
        </Collapse>
      )}

      {/* Collapsible Grain Notes & Import Runs */}
      {summary && (
        <Collapse in={showProvenanceNotes}>
          <Paper withBorder p="sm">
            <Stack gap="xs">
              <Text size="xs" c="dimmed">
                <strong>Grain &amp; completeness:</strong>{" "}
                {summary.quality.completeness_note} Search query strings are not
                ingested; observations reflect page/day URL grain.
              </Text>
              {importsQuery.data && importsQuery.data.length > 0 && (
                <Box style={{ overflowX: "auto" }}>
                  <Table verticalSpacing={4} horizontalSpacing="xs">
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>Import Run</Table.Th>
                        <Table.Th>Window</Table.Th>
                        <Table.Th>Status</Table.Th>
                        <Table.Th ta="right">Rows</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {importsQuery.data.slice(0, 5).map((run) => (
                        <Table.Tr key={run.id}>
                          <Table.Td className="pip-tabular">#{run.id}</Table.Td>
                          <Table.Td className="pip-tabular">
                            {run.date_start} → {run.date_end}
                          </Table.Td>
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
      )}

      {/* 4. Primary Investigation Table & Mobile Cards */}
      {activeListError ? (
        <AnalyticalState
          kind="error"
          title="Unable to load GSC observations"
          error={activeListError}
          actionLabel="Retry"
          onAction={() =>
            void (view === "products"
              ? productsQuery.refetch()
              : pagesQuery.refetch())
          }
        />
      ) : view === "products" ? (
        productsQuery.isPending ? (
          <AnalyticalState
            kind="loading"
            title="Loading attributed GSC products…"
          />
        ) : !productsQuery.data || productsQuery.data.items.length === 0 ? (
          <AnalyticalState
            kind="empty"
            title="No attributed products observed in GSC"
            description="No product-matched URLs recorded organic search observations for the active filters and reporting window."
          />
        ) : (
          <Stack gap="xs">
            {/* Desktop Products Table */}
            <Paper withBorder p="xs" visibleFrom="sm">
              <Box
                tabIndex={0}
                role="region"
                aria-label="GSC attributed products table"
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
                      <Table.Th>Languages / URLs</Table.Th>
                      <Table.Th
                        ta="right"
                        aria-sort={
                          productSortBy === "clicks"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortButton
                          label="Clicks"
                          active={productSortBy === "clicks"}
                          dir={sortDir}
                          onClick={() => handleSort("clicks")}
                        />
                      </Table.Th>
                      <Table.Th
                        ta="right"
                        aria-sort={
                          productSortBy === "impressions"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortButton
                          label="Impressions"
                          active={productSortBy === "impressions"}
                          dir={sortDir}
                          onClick={() => handleSort("impressions")}
                        />
                      </Table.Th>
                      <Table.Th
                        ta="right"
                        aria-sort={
                          productSortBy === "ctr"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortButton
                          label="CTR"
                          active={productSortBy === "ctr"}
                          dir={sortDir}
                          onClick={() => handleSort("ctr")}
                        />
                      </Table.Th>
                      <Table.Th
                        ta="right"
                        aria-sort={
                          productSortBy === "position"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortButton
                          label="Avg Pos"
                          active={productSortBy === "position"}
                          dir={sortDir}
                          onClick={() => handleSort("position")}
                        />
                      </Table.Th>
                      <Table.Th ta="right">Next Action</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {productsQuery.data.items.map((row) => {
                      const title = decodeHtmlEntities(row.canonical_title);
                      return (
                        <Table.Tr key={row.canonical_product_id}>
                          <Table.Td miw={220}>
                            <Anchor
                              component={Link}
                              to={buildDetailHref(row.canonical_product_id)}
                              state={{
                                returnTo,
                                returnLabel: "Channels (GSC)",
                              }}
                              size="xs"
                              fw={600}
                              style={{ color: linkColor }}
                            >
                              {title}
                            </Anchor>
                            <Text size="xs" ff="monospace" c="dimmed">
                              {row.matched_skus.join(", ") || "NO-SKU"} ·
                              Canonical #{row.canonical_product_id}
                            </Text>
                          </Table.Td>
                          <Table.Td>
                            <Group gap={4} wrap="wrap">
                              {row.matched_languages.map((lang) => (
                                <SemanticPill key={lang} tone="neutral">
                                  {lang.toUpperCase()}
                                </SemanticPill>
                              ))}
                              <Text size="xs" c="dimmed">
                                {row.matched_urls.length} URL
                                {row.matched_urls.length === 1 ? "" : "s"}
                              </Text>
                            </Group>
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            <Text size="xs" fw={600}>
                              {formatAnalyticalValue(row.clicks, "count")}
                            </Text>
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            <Text size="xs">
                              {formatAnalyticalValue(row.impressions, "count")}
                            </Text>
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            <Text size="xs">
                              {row.ctr !== null
                                ? formatAnalyticalValue(row.ctr, "ratio")
                                : "—"}
                            </Text>
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            <Text size="xs">
                              {row.avg_position !== null
                                ? formatAnalyticalValue(
                                    row.avg_position,
                                    "rank",
                                  )
                                : "—"}
                            </Text>
                          </Table.Td>
                          <Table.Td ta="right">
                            <Button
                              component={Link}
                              to={buildCohortHref(row.canonical_product_id)}
                              state={{
                                returnTo,
                                returnLabel: "Channels (GSC)",
                              }}
                              size="compact-xs"
                              variant="subtle"
                            >
                              Cohort
                            </Button>
                          </Table.Td>
                        </Table.Tr>
                      );
                    })}
                  </Table.Tbody>
                </Table>
              </Box>
            </Paper>

            {/* Mobile Products Cards (< sm) */}
            <Stack
              gap="xs"
              hiddenFrom="sm"
              aria-label="GSC attributed products list"
            >
              {productsQuery.data.items.map((row) => (
                <Paper key={row.canonical_product_id} withBorder p="xs">
                  <Stack gap={4}>
                    <Anchor
                      component={Link}
                      to={buildDetailHref(row.canonical_product_id)}
                      state={{ returnTo, returnLabel: "Channels (GSC)" }}
                      size="xs"
                      fw={700}
                      style={{ color: linkColor }}
                    >
                      {decodeHtmlEntities(row.canonical_title)}
                    </Anchor>
                    <Text size="xs" ff="monospace" c="dimmed">
                      {row.matched_skus.join(", ") || "NO-SKU"} ·{" "}
                      {row.matched_languages.join("/").toUpperCase()}
                    </Text>
                    <Group justify="space-between" gap="xs">
                      <Text size="xs" className="pip-tabular">
                        <strong>
                          {formatAnalyticalValue(row.clicks, "count")}
                        </strong>{" "}
                        clicks ·{" "}
                        {formatAnalyticalValue(row.impressions, "count")} impr
                      </Text>
                      <Text size="xs" c="dimmed" className="pip-tabular">
                        CTR{" "}
                        {row.ctr !== null
                          ? formatAnalyticalValue(row.ctr, "ratio")
                          : "—"}{" "}
                        · Pos{" "}
                        {row.avg_position !== null
                          ? formatAnalyticalValue(row.avg_position, "rank")
                          : "—"}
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
      ) : pagesQuery.isPending ? (
        <AnalyticalState
          kind="loading"
          title="Loading GSC page observations…"
        />
      ) : !pagesQuery.data || pagesQuery.data.items.length === 0 ? (
        <AnalyticalState
          kind="empty"
          title="No matching GSC page observations"
          description="No observed URLs matched your active classification or search filter in this reporting window."
          actionLabel={
            activeClassification || searchQuery ? "Clear filters" : undefined
          }
          onAction={
            activeClassification || searchQuery
              ? () => onUpdateState({ matchStatus: null, q: "", page: 1 })
              : undefined
          }
        />
      ) : (
        <Stack gap="xs">
          {/* Desktop Page Observations Table */}
          <Paper withBorder p="xs" visibleFrom="sm">
            <Box
              tabIndex={0}
              role="region"
              aria-label="GSC page observations table"
              style={{ overflowX: "auto" }}
            >
              <Table striped highlightOnHover verticalSpacing="xs">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th
                      aria-sort={
                        pageSortBy === "url"
                          ? sortDir === "asc"
                            ? "ascending"
                            : "descending"
                          : "none"
                      }
                    >
                      <SortButton
                        label="Observed URL Path"
                        active={pageSortBy === "url"}
                        dir={sortDir}
                        align="left"
                        onClick={() => handleSort("url")}
                      />
                    </Table.Th>
                    <Table.Th>Attribution Status</Table.Th>
                    <Table.Th
                      ta="right"
                      aria-sort={
                        pageSortBy === "clicks"
                          ? sortDir === "asc"
                            ? "ascending"
                            : "descending"
                          : "none"
                      }
                    >
                      <SortButton
                        label="Clicks"
                        active={pageSortBy === "clicks"}
                        dir={sortDir}
                        onClick={() => handleSort("clicks")}
                      />
                    </Table.Th>
                    <Table.Th
                      ta="right"
                      aria-sort={
                        pageSortBy === "impressions"
                          ? sortDir === "asc"
                            ? "ascending"
                            : "descending"
                          : "none"
                      }
                    >
                      <SortButton
                        label="Impressions"
                        active={pageSortBy === "impressions"}
                        dir={sortDir}
                        onClick={() => handleSort("impressions")}
                      />
                    </Table.Th>
                    <Table.Th
                      ta="right"
                      aria-sort={
                        pageSortBy === "position"
                          ? sortDir === "asc"
                            ? "ascending"
                            : "descending"
                          : "none"
                      }
                    >
                      <SortButton
                        label="Avg Pos"
                        active={pageSortBy === "position"}
                        dir={sortDir}
                        onClick={() => handleSort("position")}
                      />
                    </Table.Th>
                    <Table.Th ta="right">Next Action</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {pagesQuery.data.items.map((row) => {
                    const meta = GSC_CLASSIFICATION_META[row.classification];
                    const slugHint =
                      row.normalized_path
                        .split("/")
                        .filter(Boolean)
                        .pop()
                        ?.replace(/-/g, " ") ?? "";
                    return (
                      <Table.Tr key={`${row.raw_page_url}-${row.rule}`}>
                        <Table.Td maw={340}>
                          <Text
                            size="xs"
                            ff="monospace"
                            fw={600}
                            truncate="end"
                            title={row.raw_page_url}
                          >
                            {row.normalized_path}
                          </Text>
                          {row.canonical_title ? (
                            <Text size="xs" c="dimmed" truncate="end">
                              {decodeHtmlEntities(row.canonical_title)}
                              {row.language_code
                                ? ` · ${row.language_code.toUpperCase()}`
                                : ""}
                            </Text>
                          ) : (
                            <Text size="xs" c="dimmed" truncate="end">
                              {row.explanation}
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          <Tooltip label={row.explanation} multiline w={280}>
                            <span>
                              <SemanticPill tone={meta.tone}>
                                {meta.short}
                              </SemanticPill>
                            </span>
                          </Tooltip>
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          <Text size="xs" fw={600}>
                            {formatAnalyticalValue(row.clicks, "count")}
                          </Text>
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          <Text size="xs">
                            {formatAnalyticalValue(row.impressions, "count")}
                          </Text>
                        </Table.Td>
                        <Table.Td ta="right" className="pip-tabular">
                          <Text size="xs">
                            {row.avg_position !== null
                              ? formatAnalyticalValue(row.avg_position, "rank")
                              : "—"}
                          </Text>
                        </Table.Td>
                        <Table.Td ta="right">
                          {row.canonical_product_id !== null &&
                          row.classification === "matched_product" ? (
                            <Button
                              component={Link}
                              to={buildDetailHref(row.canonical_product_id)}
                              state={{
                                returnTo,
                                returnLabel: "Channels (GSC)",
                              }}
                              size="compact-xs"
                              variant="subtle"
                              rightSection={<ExternalLink size={11} />}
                            >
                              Inspect Product
                            </Button>
                          ) : row.classification ===
                              "unmatched_potential_product" ||
                            row.classification === "ambiguous" ? (
                            <Button
                              component={Link}
                              to={buildProductsSearchHref(row.sku ?? slugHint)}
                              state={{
                                returnTo,
                                returnLabel: "Channels (GSC)",
                              }}
                              size="compact-xs"
                              variant="subtle"
                            >
                              Search Products
                            </Button>
                          ) : (
                            <Text size="xs" c="dimmed">
                              Page-only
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

          {/* Mobile Page Observations Cards */}
          <Stack
            gap="xs"
            hiddenFrom="sm"
            aria-label="GSC page observations list"
          >
            {pagesQuery.data.items.map((row) => {
              const meta = GSC_CLASSIFICATION_META[row.classification];
              return (
                <Paper
                  key={`${row.raw_page_url}-${row.rule}`}
                  withBorder
                  p="xs"
                >
                  <Stack gap={4}>
                    <Group justify="space-between" gap="xs" wrap="nowrap">
                      <Text
                        size="xs"
                        ff="monospace"
                        fw={600}
                        truncate="end"
                        style={{ flex: 1 }}
                      >
                        {row.normalized_path}
                      </Text>
                      <SemanticPill tone={meta.tone}>{meta.short}</SemanticPill>
                    </Group>
                    <Group justify="space-between" gap="xs">
                      <Text size="xs" className="pip-tabular">
                        <strong>
                          {formatAnalyticalValue(row.clicks, "count")}
                        </strong>{" "}
                        clicks ·{" "}
                        {formatAnalyticalValue(row.impressions, "count")} impr
                      </Text>
                      {row.canonical_product_id !== null &&
                        row.classification === "matched_product" && (
                          <Anchor
                            component={Link}
                            to={buildDetailHref(row.canonical_product_id)}
                            state={{ returnTo, returnLabel: "Channels (GSC)" }}
                            size="xs"
                            fw={600}
                            style={{ color: linkColor }}
                          >
                            Inspect →
                          </Anchor>
                        )}
                    </Group>
                  </Stack>
                </Paper>
              );
            })}
          </Stack>

          <ProductPaginationBar
            page={pagesQuery.data.page}
            pageSize={pagesQuery.data.page_size}
            total={pagesQuery.data.total}
            totalPages={pagesQuery.data.total_pages}
            disabled={pagesQuery.isFetching}
            itemLabel="URLs"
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
