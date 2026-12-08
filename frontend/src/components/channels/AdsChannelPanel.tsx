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
import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import type {
  AdsMatchStatus,
  AdsProductSortField,
  AdsSortDirection,
  AdsSummary,
} from "../../api/ads";
import {
  decodeHtmlEntities,
  formatAnalyticalValue,
} from "../../domain/analyticalFormat";
import { translateApiError } from "../../query/errorTranslation";
import {
  useAdsCampaignsQuery,
  useAdsImportsQuery,
  useAdsProductsQuery,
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

const ADS_MATCH_META: Record<
  AdsMatchStatus,
  { label: string; tone: "ok" | "warn" | "danger" | "neutral" }
> = {
  matched: { label: "Matched SKU", tone: "ok" },
  ambiguous: { label: "Ambiguous SKU", tone: "warn" },
  unmatched: { label: "Unmatched Offer", tone: "warn" },
  blank: { label: "Blank ID", tone: "danger" },
};

const VALID_ADS_SORTS = new Set<AdsProductSortField>([
  "cost",
  "clicks",
  "impressions",
  "conversions",
  "conversion_value",
  "roas",
]);
const VALID_ADS_MATCHES = new Set<AdsMatchStatus>([
  "matched",
  "unmatched",
  "ambiguous",
  "blank",
]);

function SortButton({
  label,
  active,
  dir,
  onClick,
}: {
  label: string;
  active: boolean;
  dir: AdsSortDirection;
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
        justifyContent: "flex-end",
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

export interface AdsChannelPanelProps {
  accountCode: string;
  catalogCurrency: string | null;
  dateFrom: string;
  dateTo: string;
  summary: AdsSummary | undefined;
  summaryLoading: boolean;
  summaryError: ReturnType<typeof translateApiError> | null;
  onRetrySummary: () => void;
  view: ChannelView;
  matchFilter: string | null;
  feedLang: string | null;
  feedLabel: string | null;
  searchQuery: string;
  sortField: string | null;
  sortDir: AdsSortDirection;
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
      feedLang?: string | null;
      feedLabel?: string | null;
      q?: string;
      channelSort?: string | null;
      sortDir?: AdsSortDirection;
      page?: number;
      pageSize?: number;
    },
    options?: { replace?: boolean },
  ) => void;
}

export function AdsChannelPanel({
  accountCode,
  catalogCurrency,
  dateFrom,
  dateTo,
  summary,
  summaryLoading,
  summaryError,
  onRetrySummary,
  view,
  matchFilter,
  feedLang,
  feedLabel,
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
}: AdsChannelPanelProps) {
  const [showNotes, setShowNotes] = useState(false);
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

  const activeMatch: AdsMatchStatus | "" =
    matchFilter && VALID_ADS_MATCHES.has(matchFilter as AdsMatchStatus)
      ? (matchFilter as AdsMatchStatus)
      : "";

  const productSortBy: AdsProductSortField =
    sortField && VALID_ADS_SORTS.has(sortField as AdsProductSortField)
      ? (sortField as AdsProductSortField)
      : "cost";

  const productsQuery = useAdsProductsQuery({
    accountCode,
    dateFrom,
    dateTo,
    matchStatus: activeMatch,
    productLanguage: feedLang ?? undefined,
    productFeedLabel: feedLabel ?? undefined,
    q: searchQuery,
    sortBy: productSortBy,
    sortDir,
    page,
    pageSize,
    enabled: view === "products",
  });

  const campaignsQuery = useAdsCampaignsQuery({
    accountCode,
    dateFrom,
    dateTo,
    enabled: view === "observations",
  });

  const importsQuery = useAdsImportsQuery(accountCode, showNotes);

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

  const handleSort = (field: AdsProductSortField) => {
    if (productSortBy === field) {
      onUpdateState({
        channelSort: field,
        sortDir: sortDir === "desc" ? "asc" : "desc",
        page: 1,
      });
    } else {
      onUpdateState({ channelSort: field, sortDir: "desc", page: 1 });
    }
  };

  const currency = summary?.currency_code ?? "EUR";
  const currencyMismatch = Boolean(
    summary &&
    catalogCurrency &&
    summary.currency_code.toUpperCase() !== catalogCurrency.toUpperCase(),
  );

  // Market filter options derived from summary identity_coverage.by_language_market
  const languageOptions = useMemo(() => {
    if (!summary) return [];
    const unique = new Set(
      summary.identity_coverage.by_language_market
        .map((m) => m.product_language)
        .filter(Boolean),
    );
    return [...unique]
      .sort()
      .map((v) => ({ value: v, label: v.toUpperCase() }));
  }, [summary]);

  const feedLabelOptions = useMemo(() => {
    if (!summary) return [];
    const unique = new Set(
      summary.identity_coverage.by_language_market
        .map((m) => m.product_feed_label)
        .filter(Boolean),
    );
    return [...unique].sort().map((v) => ({ value: v, label: v }));
  }, [summary]);

  const skuCoverageSegments = useMemo<CompositionSegment[]>(() => {
    if (!summary) return [];
    const cov = summary.identity_coverage;
    const totalIds = Math.max(0, cov.distinct_product_item_ids);
    const pct = (n: number) => (totalIds > 0 ? (n / totalIds) * 100 : null);
    const formatSkus = (n: number) => `${n} ${n === 1 ? "SKU" : "SKUs"}`;
    return [
      {
        key: "matched",
        label: "Matched SKUs",
        value: cov.exact_matched_ids,
        formattedValue: `${formatSkus(cov.exact_matched_ids)} (${formatAnalyticalValue(cov.matched_cost_eur, "currency", currency, true)})`,
        sharePercent: pct(cov.exact_matched_ids),
        tone: "ok",
        active: view === "products" && activeMatch === "matched",
        onSelectFilter: () =>
          onUpdateState({
            channelView: "products",
            matchStatus:
              view === "products" && activeMatch === "matched"
                ? null
                : "matched",
            page: 1,
          }),
      },
      {
        key: "ambiguous",
        label: "Ambiguous SKUs",
        value: cov.ambiguous_ids,
        formattedValue: formatSkus(cov.ambiguous_ids),
        sharePercent: pct(cov.ambiguous_ids),
        tone: "warn",
        active: view === "products" && activeMatch === "ambiguous",
        onSelectFilter: () =>
          onUpdateState({
            channelView: "products",
            matchStatus:
              view === "products" && activeMatch === "ambiguous"
                ? null
                : "ambiguous",
            page: 1,
          }),
      },
      {
        key: "unmatched",
        label: "Unmatched SKUs",
        value: cov.unmatched_ids,
        formattedValue: formatSkus(cov.unmatched_ids),
        sharePercent: pct(cov.unmatched_ids),
        tone: "neutral",
        active: view === "products" && activeMatch === "unmatched",
        onSelectFilter: () =>
          onUpdateState({
            channelView: "products",
            matchStatus:
              view === "products" && activeMatch === "unmatched"
                ? null
                : "unmatched",
            page: 1,
          }),
      },
    ];
  }, [summary, currency, view, activeMatch, onUpdateState]);

  if (summaryError) {
    return (
      <AnalyticalState
        kind={
          summaryError.kind === "unauthorized" ||
          summaryError.kind === "forbidden"
            ? "unauthorized"
            : "error"
        }
        title="Unable to load Google Ads summary"
        error={summaryError}
        actionLabel="Retry Ads summary"
        onAction={onRetrySummary}
      />
    );
  }

  if (summaryLoading && !summary) {
    return (
      <AnalyticalState
        kind="loading"
        title="Loading Google Ads spend and Shopping attribution…"
        description="Separating campaign totals, Shopping SKU performance, and residual non-Shopping spend."
      />
    );
  }

  const activeListError =
    view === "products"
      ? productsQuery.isError
        ? translateApiError(productsQuery.error)
        : null
      : campaignsQuery.isError
        ? translateApiError(campaignsQuery.error)
        : null;

  const residualSpend =
    summary?.residual_campaign_cost_eur ??
    (summary
      ? String(
          Math.max(
            0,
            Number(summary.campaign_cost_eur) -
              Number(summary.product_cost_eur),
          ).toFixed(2),
        )
      : "0.00");

  const shoppingOfferRoas =
    summary && Number(summary.product_cost_eur) > 0
      ? Number(summary.product_conversions_value) /
        Number(summary.product_cost_eur)
      : null;

  const unattributedShoppingSpend = summary
    ? Math.max(
        0,
        Number(summary.product_cost_eur) -
          Number(summary.identity_coverage.matched_cost_eur),
      ).toFixed(2)
    : "0.00";

  return (
    <Stack gap="sm">
      {/* Currency mismatch alert (only when Ads account currency differs from catalog) */}
      {currencyMismatch && catalogCurrency && (
        <Alert
          role="status"
          py="xs"
          px="sm"
          icon={<ShieldAlert size={15} />}
          title={`Currency mismatch (${currency} Ads account vs ${catalogCurrency} catalog)`}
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
          <Text size="xs" style={{ color: warnColors.fg }}>
            Google Ads figures are reported in <strong>{currency}</strong> while
            catalog snapshot prices are in <strong>{catalogCurrency}</strong>.
            Do not combine across currencies.
          </Text>
        </Alert>
      )}

      {/* 1. Main Channel Observations (Explicit Campaign vs Shopping vs Residual Separation) */}
      {summary && (
        <SimpleGrid cols={{ base: 2, sm: 4 }} spacing="xs">
          <Paper withBorder p="xs">
            <Text size="xs" c="dimmed">
              Campaign Total Spend
            </Text>
            <Text size="lg" fw={700} className="pip-tabular">
              {formatAnalyticalValue(
                summary.campaign_cost_eur,
                "currency",
                currency,
                true,
              )}
            </Text>
            <Text size="xs" c="dimmed" className="pip-tabular">
              {formatAnalyticalValue(summary.campaign_clicks, "count")} clicks ·
              Conv. value{" "}
              {formatAnalyticalValue(
                summary.campaign_conversions_value,
                "currency",
                currency,
                true,
              )}{" "}
              ·{" "}
              {summary.campaign_roas !== null
                ? `${formatAnalyticalValue(summary.campaign_roas, "roas")} campaign ROAS`
                : "ROAS —"}
            </Text>
          </Paper>

          <Paper withBorder p="xs">
            <Text size="xs" c="dimmed">
              Shopping Offer Spend
            </Text>
            <Text size="lg" fw={700} className="pip-tabular">
              {formatAnalyticalValue(
                summary.product_cost_eur,
                "currency",
                currency,
                true,
              )}
            </Text>
            <Text size="xs" c="dimmed" className="pip-tabular">
              {formatAnalyticalValue(summary.product_clicks, "count")} clicks ·
              Conv. value{" "}
              {formatAnalyticalValue(
                summary.product_conversions_value,
                "currency",
                currency,
                true,
              )}{" "}
              ·{" "}
              {shoppingOfferRoas !== null
                ? `${formatAnalyticalValue(shoppingOfferRoas, "roas")} Shopping ROAS`
                : "ROAS —"}
            </Text>
          </Paper>

          <Paper withBorder p="xs">
            <Text size="xs" c="dimmed">
              Residual Campaign Spend
            </Text>
            <Text size="lg" fw={700} className="pip-tabular">
              {formatAnalyticalValue(residualSpend, "currency", currency, true)}
            </Text>
            <Text size="xs" c="dimmed">
              Campaign spend outside Shopping offer facts
            </Text>
          </Paper>

          <Paper withBorder p="xs">
            <Text size="xs" c="dimmed">
              Product-Attributed Shopping Spend
            </Text>
            <Text size="lg" fw={700} className="pip-tabular">
              {formatAnalyticalValue(
                summary.identity_coverage.matched_cost_eur,
                "currency",
                currency,
                true,
              )}
            </Text>
            <Text size="xs" c="dimmed" className="pip-tabular">
              Unattributed{" "}
              {formatAnalyticalValue(
                unattributedShoppingSpend,
                "currency",
                currency,
                true,
              )}{" "}
              · Matched conv. value{" "}
              {formatAnalyticalValue(
                summary.identity_coverage.matched_conversions_value,
                "currency",
                currency,
                true,
              )}{" "}
              (DDA, not Woo orders)
            </Text>
          </Paper>
        </SimpleGrid>
      )}

      {/* 2. Shopping SKU Identity Coverage Bar */}
      {summary && (
        <AttributionCompositionBar
          title="Shopping SKU Identity Coverage (Distinct SKUs)"
          subtitle="Counts distinct normalized SKUs across Shopping feeds; the table below lists feed-specific (SKU, language, feed) offers. Click a status to filter."
          segments={skuCoverageSegments}
          ariaLabel="Google Ads Shopping SKU attribution coverage"
        />
      )}

      {/* 3. Exploration Controls */}
      <Paper withBorder px="sm" py="xs">
        <Group justify="space-between" align="center" wrap="wrap" gap="xs">
          <Group gap="xs" wrap="wrap" align="center">
            <SegmentedControl
              size="xs"
              aria-label="Google Ads investigation view"
              value={view}
              onChange={(val) =>
                onUpdateState({
                  channelView: val as ChannelView,
                  channelSort: null,
                  page: 1,
                })
              }
              data={[
                { label: "Shopping Offers (SKU)", value: "products" },
                { label: "Campaigns", value: "observations" },
              ]}
            />

            {view === "products" && (
              <>
                <TextInput
                  aria-label="Search Shopping offers by SKU or title"
                  placeholder="Search SKU, offer ID, or title…"
                  size="xs"
                  w={{ base: "100%", sm: 210 }}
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
                        aria-label="Clear Ads search"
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

                <Select
                  aria-label="Filter by Shopping SKU match status"
                  size="xs"
                  w={165}
                  clearable
                  placeholder="All match states"
                  value={activeMatch || null}
                  onChange={(val) =>
                    onUpdateState({ matchStatus: val ?? null, page: 1 })
                  }
                  data={Object.entries(ADS_MATCH_META).map(([key, meta]) => ({
                    value: key,
                    label: meta.label,
                  }))}
                />

                {languageOptions.length > 1 && (
                  <Select
                    aria-label="Filter by feed language"
                    size="xs"
                    w={110}
                    clearable
                    placeholder="Language"
                    value={feedLang}
                    onChange={(val) =>
                      onUpdateState({ feedLang: val ?? null, page: 1 })
                    }
                    data={languageOptions}
                  />
                )}

                {feedLabelOptions.length > 1 && (
                  <Select
                    aria-label="Filter by feed label"
                    size="xs"
                    w={110}
                    clearable
                    placeholder="Feed"
                    value={feedLabel}
                    onChange={(val) =>
                      onUpdateState({ feedLabel: val ?? null, page: 1 })
                    }
                    data={feedLabelOptions}
                  />
                )}
              </>
            )}
          </Group>

          <Button
            size="compact-xs"
            variant="subtle"
            aria-expanded={showNotes}
            rightSection={
              showNotes ? <ChevronUp size={12} /> : <ChevronDown size={12} />
            }
            onClick={() => setShowNotes((v) => !v)}
          >
            Attribution rules &amp; imports
          </Button>
        </Group>
      </Paper>

      {/* Collapsible Grain Limitations & Import Runs */}
      {summary && (
        <Collapse in={showNotes}>
          <Paper withBorder p="sm">
            <Stack gap="xs">
              {summary.limitations.map((lim) => (
                <Text key={lim} size="xs" c="dimmed">
                  • {lim}
                </Text>
              ))}
              {importsQuery.data && importsQuery.data.length > 0 && (
                <Box style={{ overflowX: "auto" }}>
                  <Table verticalSpacing={4} horizontalSpacing="xs">
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>Import Run</Table.Th>
                        <Table.Th>Report Type</Table.Th>
                        <Table.Th>Window</Table.Th>
                        <Table.Th>Status</Table.Th>
                        <Table.Th ta="right">Rows</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {importsQuery.data.slice(0, 5).map((run) => (
                        <Table.Tr key={run.id}>
                          <Table.Td className="pip-tabular">#{run.id}</Table.Td>
                          <Table.Td>{run.report_type}</Table.Td>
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

      {/* 4. Primary Investigation Tables & Mobile Cards */}
      {activeListError ? (
        <AnalyticalState
          kind="error"
          title="Unable to load Google Ads observations"
          error={activeListError}
          actionLabel="Retry"
          onAction={() =>
            void (view === "products"
              ? productsQuery.refetch()
              : campaignsQuery.refetch())
          }
        />
      ) : view === "products" ? (
        productsQuery.isPending ? (
          <AnalyticalState
            kind="loading"
            title="Loading Shopping offer observations…"
          />
        ) : !productsQuery.data || productsQuery.data.items.length === 0 ? (
          <AnalyticalState
            kind="empty"
            title="No Shopping offer observations match your filters"
            description="Adjust the match status or search filter, or switch to Campaigns to inspect non-Shopping spend."
            actionLabel={
              activeMatch || searchQuery || feedLang || feedLabel
                ? "Clear filters"
                : undefined
            }
            onAction={
              activeMatch || searchQuery || feedLang || feedLabel
                ? () =>
                    onUpdateState({
                      matchStatus: null,
                      q: "",
                      feedLang: null,
                      feedLabel: null,
                      page: 1,
                    })
                : undefined
            }
          />
        ) : (
          <Stack gap="xs">
            {/* Desktop Server-Sorted Shopping Offers Table */}
            <Paper withBorder p="xs" visibleFrom="sm">
              <Box
                tabIndex={0}
                role="region"
                aria-label="Google Ads Shopping offers table"
                style={{ overflowX: "auto" }}
              >
                <Table striped highlightOnHover verticalSpacing="xs">
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Offer / Product</Table.Th>
                      <Table.Th>SKU Attribution</Table.Th>
                      <Table.Th
                        ta="right"
                        aria-sort={
                          productSortBy === "cost"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortButton
                          label={`Spend (${currency})`}
                          active={productSortBy === "cost"}
                          dir={sortDir}
                          onClick={() => handleSort("cost")}
                        />
                      </Table.Th>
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
                          productSortBy === "conversions"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortButton
                          label="Conv."
                          active={productSortBy === "conversions"}
                          dir={sortDir}
                          onClick={() => handleSort("conversions")}
                        />
                      </Table.Th>
                      <Table.Th
                        ta="right"
                        aria-sort={
                          productSortBy === "conversion_value"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortButton
                          label={`Conv. Value (${currency})`}
                          active={productSortBy === "conversion_value"}
                          dir={sortDir}
                          onClick={() => handleSort("conversion_value")}
                        />
                      </Table.Th>
                      <Table.Th
                        ta="right"
                        aria-sort={
                          productSortBy === "roas"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortButton
                          label="ROAS"
                          active={productSortBy === "roas"}
                          dir={sortDir}
                          onClick={() => handleSort("roas")}
                        />
                      </Table.Th>
                      <Table.Th ta="right">Next Action</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {productsQuery.data.items.map((row) => {
                      const meta = ADS_MATCH_META[row.match_status];
                      const rowKey = `${row.merchant_id}-${row.product_item_id}-${row.product_language}-${row.product_feed_label}`;
                      return (
                        <Table.Tr key={rowKey}>
                          <Table.Td miw={220}>
                            {row.canonical_product_id !== null &&
                            row.match_status === "matched" &&
                            row.canonical_title ? (
                              <Anchor
                                component={Link}
                                to={buildDetailHref(row.canonical_product_id)}
                                state={{
                                  returnTo,
                                  returnLabel: "Channels (Paid Ads)",
                                }}
                                size="xs"
                                fw={600}
                                style={{ color: linkColor }}
                              >
                                {decodeHtmlEntities(row.canonical_title)}
                              </Anchor>
                            ) : (
                              <Text size="xs" ff="monospace" fw={600}>
                                {row.product_item_id}
                              </Text>
                            )}
                            <Text size="xs" ff="monospace" c="dimmed">
                              {row.normalized_sku ?? row.product_item_id} ·{" "}
                              {row.product_language.toUpperCase()}/
                              {row.product_feed_label}
                            </Text>
                          </Table.Td>
                          <Table.Td>
                            <Tooltip label={row.explanation} multiline w={280}>
                              <span>
                                <SemanticPill tone={meta.tone}>
                                  {meta.label}
                                </SemanticPill>
                              </span>
                            </Tooltip>
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            <Text size="xs" fw={600}>
                              {formatAnalyticalValue(
                                row.cost_eur,
                                "currency",
                                currency,
                                true,
                              )}
                            </Text>
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            <Text size="xs">
                              {formatAnalyticalValue(row.clicks, "count")}
                            </Text>
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            <Text size="xs">
                              {formatAnalyticalValue(
                                row.conversions,
                                "decimal",
                              )}
                            </Text>
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            <Text size="xs" fw={600}>
                              {formatAnalyticalValue(
                                row.conversions_value,
                                "currency",
                                currency,
                                true,
                              )}
                            </Text>
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            <Text size="xs" fw={600}>
                              {row.roas !== null
                                ? formatAnalyticalValue(row.roas, "roas")
                                : "—"}
                            </Text>
                          </Table.Td>
                          <Table.Td ta="right">
                            {row.canonical_product_id !== null &&
                            row.match_status === "matched" ? (
                              <Group gap={4} justify="flex-end" wrap="nowrap">
                                <Button
                                  component={Link}
                                  to={buildDetailHref(row.canonical_product_id)}
                                  state={{
                                    returnTo,
                                    returnLabel: "Channels (Paid Ads)",
                                  }}
                                  size="compact-xs"
                                  variant="subtle"
                                  rightSection={<ExternalLink size={11} />}
                                >
                                  Inspect
                                </Button>
                                <Button
                                  component={Link}
                                  to={buildCohortHref(row.canonical_product_id)}
                                  state={{
                                    returnTo,
                                    returnLabel: "Channels (Paid Ads)",
                                  }}
                                  size="compact-xs"
                                  variant="subtle"
                                >
                                  Cohort
                                </Button>
                              </Group>
                            ) : (
                              <Button
                                component={Link}
                                to={buildProductsSearchHref(
                                  row.normalized_sku ?? row.product_item_id,
                                )}
                                state={{
                                  returnTo,
                                  returnLabel: "Channels (Paid Ads)",
                                }}
                                size="compact-xs"
                                variant="subtle"
                              >
                                Search &apos;
                                {row.normalized_sku ?? row.product_item_id}
                                &apos;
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

            {/* Mobile Shopping Offers Cards */}
            <Stack
              gap="xs"
              hiddenFrom="sm"
              aria-label="Google Ads Shopping offers list"
            >
              {productsQuery.data.items.map((row) => {
                const meta = ADS_MATCH_META[row.match_status];
                const rowKey = `${row.merchant_id}-${row.product_item_id}-${row.product_language}-${row.product_feed_label}`;
                return (
                  <Paper key={rowKey} withBorder p="xs">
                    <Stack gap={4}>
                      <Group justify="space-between" gap="xs" wrap="nowrap">
                        {row.canonical_product_id !== null &&
                        row.match_status === "matched" &&
                        row.canonical_title ? (
                          <Anchor
                            component={Link}
                            to={buildDetailHref(row.canonical_product_id)}
                            state={{
                              returnTo,
                              returnLabel: "Channels (Paid Ads)",
                            }}
                            size="xs"
                            fw={700}
                            style={{ color: linkColor }}
                          >
                            {decodeHtmlEntities(row.canonical_title)}
                          </Anchor>
                        ) : (
                          <Text size="xs" ff="monospace" fw={700}>
                            {row.product_item_id}
                          </Text>
                        )}
                        <SemanticPill tone={meta.tone}>
                          {meta.label}
                        </SemanticPill>
                      </Group>
                      <Group justify="space-between" gap="xs">
                        <Text size="xs" className="pip-tabular">
                          Spend{" "}
                          <strong>
                            {formatAnalyticalValue(
                              row.cost_eur,
                              "currency",
                              currency,
                              true,
                            )}
                          </strong>{" "}
                          · ROAS{" "}
                          <strong>
                            {row.roas !== null
                              ? formatAnalyticalValue(row.roas, "roas")
                              : "—"}
                          </strong>
                        </Text>
                        {row.match_status !== "matched" && (
                          <Anchor
                            component={Link}
                            to={buildProductsSearchHref(
                              row.normalized_sku ?? row.product_item_id,
                            )}
                            state={{
                              returnTo,
                              returnLabel: "Channels (Paid Ads)",
                            }}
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
              page={productsQuery.data.page}
              pageSize={productsQuery.data.page_size}
              total={productsQuery.data.total}
              totalPages={productsQuery.data.total_pages}
              disabled={productsQuery.isFetching}
              itemLabel="offers"
              onPageChange={(nextPage) => onUpdateState({ page: nextPage })}
              onPageSizeChange={(nextSize) =>
                onUpdateState({ pageSize: nextSize, page: 1 })
              }
            />
          </Stack>
        )
      ) : campaignsQuery.isPending ? (
        <AnalyticalState kind="loading" title="Loading Google Ads campaigns…" />
      ) : !campaignsQuery.data || campaignsQuery.data.length === 0 ? (
        <AnalyticalState
          kind="empty"
          title="No Google Ads campaign observations in this window"
          description="No campaign performance rows were imported for this account and reporting window."
        />
      ) : (
        <Paper withBorder p="xs">
          <Box
            tabIndex={0}
            role="region"
            aria-label="Google Ads campaigns table"
            style={{ overflowX: "auto" }}
          >
            <Table striped highlightOnHover verticalSpacing="xs">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Campaign</Table.Th>
                  <Table.Th>Channel Type</Table.Th>
                  <Table.Th ta="right">Spend ({currency})</Table.Th>
                  <Table.Th ta="right">Clicks</Table.Th>
                  <Table.Th ta="right">Impressions</Table.Th>
                  <Table.Th ta="right">Conv.</Table.Th>
                  <Table.Th ta="right">Conv. Value ({currency})</Table.Th>
                  <Table.Th ta="right">ROAS</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {campaignsQuery.data.map((c) => (
                  <Table.Tr key={c.campaign_id}>
                    <Table.Td miw={200}>
                      <Text size="xs" fw={600}>
                        {c.campaign_name}
                      </Text>
                      <Text size="xs" ff="monospace" c="dimmed">
                        ID {c.campaign_id} · {c.campaign_status}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <SemanticPill
                        tone={
                          c.advertising_channel_type === "SEARCH"
                            ? "neutral"
                            : "accent"
                        }
                      >
                        {c.advertising_channel_type}
                      </SemanticPill>
                    </Table.Td>
                    <Table.Td ta="right" className="pip-tabular">
                      <Text size="xs" fw={600}>
                        {formatAnalyticalValue(
                          c.cost_eur,
                          "currency",
                          currency,
                          true,
                        )}
                      </Text>
                    </Table.Td>
                    <Table.Td ta="right" className="pip-tabular">
                      {formatAnalyticalValue(c.clicks, "count")}
                    </Table.Td>
                    <Table.Td ta="right" className="pip-tabular">
                      {formatAnalyticalValue(c.impressions, "count")}
                    </Table.Td>
                    <Table.Td ta="right" className="pip-tabular">
                      {formatAnalyticalValue(c.conversions, "decimal")}
                    </Table.Td>
                    <Table.Td ta="right" className="pip-tabular">
                      {formatAnalyticalValue(
                        c.conversions_value,
                        "currency",
                        currency,
                        true,
                      )}
                    </Table.Td>
                    <Table.Td ta="right" className="pip-tabular">
                      <Text size="xs" fw={600}>
                        {c.roas !== null
                          ? formatAnalyticalValue(c.roas, "roas")
                          : "—"}
                      </Text>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Box>
        </Paper>
      )}
    </Stack>
  );
}
