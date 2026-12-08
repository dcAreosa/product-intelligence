import {
  Alert,
  Anchor,
  Box,
  Code,
  Group,
  Paper,
  SimpleGrid,
  Stack,
  Table,
  Text,
  Title,
} from "@mantine/core";
import { Info } from "lucide-react";
import { Link } from "react-router";
import {
  decodeHtmlEntities,
  formatAnalyticalValue,
} from "../../domain/analyticalFormat";
import { translateApiError } from "../../query/errorTranslation";
import { useAttributionQualityDiagnosticsQuery } from "../../query/useStewardshipQueries";
import { AnalyticalState } from "../analytical/AnalyticalState";
import { SemanticPill } from "../analytical/SemanticPill";

export interface AttributionQualityPanelProps {
  sourceCode: string | null;
  dateFrom: string;
  dateTo: string;
  gscPropertyCode: string | null;
  ga4PropertyCode: string | null;
  adsAccountCode: string | null;
  buildProductDetailHref: (canonicalId: number) => string;
  buildProductsSearchHref: (q: string) => string;
}

export function AttributionQualityPanel({
  sourceCode,
  dateFrom,
  dateTo,
  gscPropertyCode,
  ga4PropertyCode,
  adsAccountCode,
  buildProductDetailHref,
  buildProductsSearchHref,
}: AttributionQualityPanelProps) {
  const query = useAttributionQualityDiagnosticsQuery({
    sourceCode,
    dateFrom,
    dateTo,
    gscProperty: gscPropertyCode,
    ga4Property: ga4PropertyCode,
    adsAccount: adsAccountCode,
    limit: 50,
    enabled: Boolean(sourceCode && dateFrom && dateTo),
  });

  if (query.isLoading) {
    return (
      <AnalyticalState
        kind="loading"
        title="Loading attribution quality diagnostics…"
        description="Evaluating GSC unresolved URLs, GA4 ambiguous/supplementary/unmatched items, and Ads Shopping identifiers."
      />
    );
  }
  if (query.isError) {
    return (
      <AnalyticalState
        kind="error"
        title="Could not load attribution quality diagnostics"
        error={translateApiError(query.error)}
        actionLabel="Retry"
        onAction={() => void query.refetch()}
      />
    );
  }
  const data = query.data;
  if (!data) {
    return (
      <AnalyticalState
        kind="empty"
        title="Select a store and reporting window"
        description="Attribution quality diagnostics follow the active store and date range."
      />
    );
  }

  const ga4Currency = data.ga4.currency_code ?? "EUR";
  const adsCurrency = data.ads.currency_code ?? "EUR";

  return (
    <Stack gap="md">
      <Paper withBorder p="md" radius="md">
        <Title order={3} size="h4">
          Unified Cross-Channel Attribution Quality
        </Title>
        <Text size="sm" c="dimmed" mt={4}>
          Source-scoped attribution diagnostics for{" "}
          <Code>{data.source_code}</Code> across <Code>{data.date_from}</Code>{" "}
          to <Code>{data.date_to}</Code>. Channel metrics are reported in their
          native grains without composite scoring or metric redistribution.
        </Text>
      </Paper>

      {data.cross_channel_corroborations.length > 0 && (
        <Paper withBorder p="md" radius="md">
          <Title order={4} size="h5" mb="xs">
            Cross-Channel Exact Identifier Corroborations (
            {data.cross_channel_corroborations.length})
          </Title>
          <Text size="xs" c="dimmed" mb="sm">
            Exact normalized identifiers appearing across multiple diagnostic
            surfaces. No equivalence is inferred from URL strings alone.
          </Text>
          <Table.ScrollContainer minWidth={680}>
            <Table striped highlightOnHover withTableBorder fz="xs">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Identifier</Table.Th>
                  <Table.Th>Surfaces</Table.Th>
                  <Table.Th ta="right">GA4 Revenue</Table.Th>
                  <Table.Th ta="right">Ads Spend</Table.Th>
                  <Table.Th>Evidence</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {data.cross_channel_corroborations.map((c) => (
                  <Table.Tr key={c.normalized_identifier}>
                    <Table.Td ff="monospace" fw={600}>
                      <Anchor
                        component={Link}
                        to={buildProductsSearchHref(c.normalized_identifier)}
                        size="xs"
                      >
                        {c.normalized_identifier}
                      </Anchor>
                    </Table.Td>
                    <Table.Td>
                      <Group gap={4} wrap="wrap">
                        {c.channels.map((ch) => (
                          <SemanticPill
                            key={ch}
                            tone={
                              ch.includes("ambiguous") ||
                              ch.includes("duplicate")
                                ? "warn"
                                : "neutral"
                            }
                          >
                            {ch}
                          </SemanticPill>
                        ))}
                      </Group>
                    </Table.Td>
                    <Table.Td ta="right" className="pip-num">
                      {c.ga4_revenue !== null
                        ? formatAnalyticalValue(
                            c.ga4_revenue,
                            "currency",
                            ga4Currency,
                          )
                        : "—"}
                    </Table.Td>
                    <Table.Td ta="right" className="pip-num">
                      {c.ads_cost !== null
                        ? formatAnalyticalValue(
                            c.ads_cost,
                            "currency",
                            adsCurrency,
                          )
                        : "—"}
                    </Table.Td>
                    <Table.Td>
                      <Text size="xs" c="dimmed">
                        {c.note}
                      </Text>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        </Paper>
      )}

      {/* GA4 Diagnostics */}
      <Paper withBorder p="md" radius="md">
        <Group justify="space-between" align="center" wrap="wrap" mb="sm">
          <Box>
            <Title order={4} size="h5">
              GA4 Item Attribution &amp; Supplementary Classification
            </Title>
            <Text size="xs" c="dimmed">
              {data.ga4.availability === "configured"
                ? `Property ${data.ga4.property_code} · ${data.ga4.configured_classification_rules} property-scoped classification rule(s) configured`
                : `Status: ${data.ga4.availability}`}
            </Text>
          </Box>
          <SemanticPill
            tone={data.ga4.availability === "configured" ? "ok" : "neutral"}
          >
            {data.ga4.availability}
          </SemanticPill>
        </Group>

        {data.ga4.availability === "configured" && (
          <Stack gap="sm">
            <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="sm">
              <Paper withBorder p="sm" radius="sm">
                <Text size="xs" c="dimmed">
                  Ambiguous SKUs (withheld)
                </Text>
                <Text fw={700} size="md" className="pip-num">
                  {data.ga4.ambiguous_distinct_item_ids} IDs ·{" "}
                  {formatAnalyticalValue(
                    data.ga4.ambiguous_totals.item_revenue,
                    "currency",
                    ga4Currency,
                  )}
                </Text>
                <Text size="xs" c="dimmed">
                  {data.ga4.ambiguous_fact_rows} rows ·{" "}
                  {data.ga4.ambiguous_totals.items_viewed} views ·{" "}
                  {data.ga4.ambiguous_totals.items_purchased} purch
                </Text>
              </Paper>

              <Paper withBorder p="sm" radius="sm">
                <Text size="xs" c="dimmed">
                  Classified supplementary add-ons
                </Text>
                <Text fw={700} size="md" className="pip-num">
                  {data.ga4.supplementary_distinct_item_ids} IDs ·{" "}
                  {formatAnalyticalValue(
                    data.ga4.supplementary_totals.item_revenue,
                    "currency",
                    ga4Currency,
                  )}
                </Text>
                <Text size="xs" c="dimmed">
                  {data.ga4.supplementary_fact_rows} rows ·{" "}
                  {data.ga4.supplementary_totals.items_added_to_cart} ATC ·{" "}
                  {data.ga4.supplementary_totals.items_purchased} purch (not
                  allocated to parents)
                </Text>
              </Paper>

              <Paper withBorder p="sm" radius="sm">
                <Text size="xs" c="dimmed">
                  Unclassified unmatched items
                </Text>
                <Text fw={700} size="md" className="pip-num">
                  {data.ga4.unmatched_unclassified_distinct_item_ids} IDs ·{" "}
                  {formatAnalyticalValue(
                    data.ga4.unmatched_unclassified_totals.item_revenue,
                    "currency",
                    ga4Currency,
                  )}
                </Text>
                <Text size="xs" c="dimmed">
                  {data.ga4.unmatched_unclassified_fact_rows} rows ·{" "}
                  {data.ga4.unmatched_unclassified_totals.items_viewed} views ·{" "}
                  {data.ga4.unmatched_unclassified_totals.items_purchased} purch
                </Text>
              </Paper>
            </SimpleGrid>

            {data.ga4.ambiguous_items.length > 0 && (
              <Box>
                <Text size="xs" fw={700} mb={4}>
                  Ambiguous GA4 Identifiers ({data.ga4.ambiguous_items.length})
                </Text>
                <Table.ScrollContainer minWidth={640}>
                  <Table striped withTableBorder fz="xs">
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>Item ID</Table.Th>
                        <Table.Th ta="right">Rows</Table.Th>
                        <Table.Th ta="right">Views</Table.Th>
                        <Table.Th ta="right">ATC</Table.Th>
                        <Table.Th ta="right">Purchases</Table.Th>
                        <Table.Th ta="right">Revenue</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {data.ga4.ambiguous_items.map((item) => (
                        <Table.Tr key={item.item_id}>
                          <Table.Td ff="monospace" fw={600}>
                            <Anchor
                              component={Link}
                              to={buildProductsSearchHref(item.item_id)}
                              size="xs"
                            >
                              {item.item_id}
                            </Anchor>
                          </Table.Td>
                          <Table.Td ta="right" className="pip-num">
                            {item.observation_rows}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-num">
                            {item.items_viewed}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-num">
                            {item.items_added_to_cart}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-num">
                            {item.items_purchased}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-num">
                            {formatAnalyticalValue(
                              item.item_revenue,
                              "currency",
                              ga4Currency,
                            )}
                          </Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </Table.ScrollContainer>
              </Box>
            )}

            {data.ga4.supplementary_items.length > 0 && (
              <Box>
                <Text size="xs" fw={700} mb={4}>
                  Classified Supplementary GA4 Items (
                  {Math.min(15, data.ga4.supplementary_items.length)} shown of{" "}
                  {data.ga4.supplementary_distinct_item_ids})
                </Text>
                <Table.ScrollContainer minWidth={720}>
                  <Table striped withTableBorder fz="xs">
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>Item ID</Table.Th>
                        <Table.Th>Rule &amp; Status</Table.Th>
                        <Table.Th>Observed Parent SKU (item_variant)</Table.Th>
                        <Table.Th ta="right">ATC</Table.Th>
                        <Table.Th ta="right">Purchases</Table.Th>
                        <Table.Th ta="right">Revenue</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {data.ga4.supplementary_items.slice(0, 15).map((item) => (
                        <Table.Tr key={item.item_id}>
                          <Table.Td ff="monospace" fw={600}>
                            {item.item_id}
                          </Table.Td>
                          <Table.Td>
                            <Group gap={4}>
                              <SemanticPill tone="neutral">
                                {item.classification_label ??
                                  "Supplementary add-on"}
                              </SemanticPill>
                              <SemanticPill tone="neutral">
                                {item.attribution_status}
                              </SemanticPill>
                            </Group>
                          </Table.Td>
                          <Table.Td>
                            {item.observed_parent_skus.length > 0 ? (
                              <Stack gap={2}>
                                <Text size="xs" ff="monospace">
                                  {item.observed_parent_skus
                                    .slice(0, 3)
                                    .join(", ")}
                                  {item.observed_parent_skus.length > 3
                                    ? ` (+${item.observed_parent_skus.length - 3})`
                                    : ""}
                                </Text>
                                {item.parent_resolution_status === "resolved" &&
                                item.resolved_parent_canonical_id !== null ? (
                                  <Anchor
                                    component={Link}
                                    to={buildProductDetailHref(
                                      item.resolved_parent_canonical_id,
                                    )}
                                    size="xs"
                                    lineClamp={1}
                                  >
                                    {decodeHtmlEntities(
                                      item.resolved_parent_title ??
                                        `Canonical #${item.resolved_parent_canonical_id}`,
                                    )}
                                  </Anchor>
                                ) : (
                                  <Text size="xs" c="dimmed">
                                    Parent: {item.parent_resolution_status}
                                  </Text>
                                )}
                              </Stack>
                            ) : (
                              <Text size="xs" c="dimmed">
                                None observed
                              </Text>
                            )}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-num">
                            {item.items_added_to_cart}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-num">
                            {item.items_purchased}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-num">
                            {formatAnalyticalValue(
                              item.item_revenue,
                              "currency",
                              ga4Currency,
                            )}
                          </Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </Table.ScrollContainer>
              </Box>
            )}

            {data.ga4.unmatched_items.length > 0 && (
              <Box>
                <Text size="xs" fw={700} mb={4}>
                  Unclassified Unmatched GA4 Items (
                  {data.ga4.unmatched_items.length})
                </Text>
                <Table.ScrollContainer minWidth={600}>
                  <Table striped withTableBorder fz="xs">
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>Item ID</Table.Th>
                        <Table.Th ta="right">Rows</Table.Th>
                        <Table.Th ta="right">Views</Table.Th>
                        <Table.Th ta="right">ATC</Table.Th>
                        <Table.Th ta="right">Purchases</Table.Th>
                        <Table.Th ta="right">Revenue</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {data.ga4.unmatched_items.map((item) => (
                        <Table.Tr key={item.item_id}>
                          <Table.Td ff="monospace" fw={600}>
                            {item.item_id}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-num">
                            {item.observation_rows}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-num">
                            {item.items_viewed}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-num">
                            {item.items_added_to_cart}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-num">
                            {item.items_purchased}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-num">
                            {formatAnalyticalValue(
                              item.item_revenue,
                              "currency",
                              ga4Currency,
                            )}
                          </Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </Table.ScrollContainer>
              </Box>
            )}
          </Stack>
        )}
      </Paper>

      {/* Google Ads Diagnostics */}
      <Paper withBorder p="md" radius="md">
        <Group justify="space-between" align="center" wrap="wrap" mb="sm">
          <Box>
            <Title order={4} size="h5">
              Google Ads Shopping Identifier Diagnostics
            </Title>
            <Text size="xs" c="dimmed">
              {data.ads.availability === "configured"
                ? `Account ${data.ads.account_code}`
                : `Status: ${data.ads.availability}`}
            </Text>
          </Box>
          <SemanticPill
            tone={data.ads.availability === "configured" ? "ok" : "neutral"}
          >
            {data.ads.availability}
          </SemanticPill>
        </Group>

        {data.ads.availability === "configured" && (
          <Stack gap="sm">
            <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="sm">
              <Paper withBorder p="sm" radius="sm">
                <Text size="xs" c="dimmed">
                  Ambiguous SKUs
                </Text>
                <Text fw={700} size="md" className="pip-num">
                  {data.ads.ambiguous_distinct_identifiers} SKUs ·{" "}
                  {formatAnalyticalValue(
                    data.ads.ambiguous_totals.cost,
                    "currency",
                    adsCurrency,
                  )}
                </Text>
                <Text size="xs" c="dimmed">
                  {data.ads.ambiguous_distinct_offers} offers ·{" "}
                  {data.ads.ambiguous_fact_rows} rows ·{" "}
                  {data.ads.ambiguous_totals.clicks} clicks
                </Text>
              </Paper>

              <Paper withBorder p="sm" radius="sm">
                <Text size="xs" c="dimmed">
                  Unmatched SKUs
                </Text>
                <Text fw={700} size="md" className="pip-num">
                  {data.ads.unmatched_distinct_identifiers} SKUs ·{" "}
                  {formatAnalyticalValue(
                    data.ads.unmatched_totals.cost,
                    "currency",
                    adsCurrency,
                  )}
                </Text>
                <Text size="xs" c="dimmed">
                  {data.ads.unmatched_distinct_offers} offers ·{" "}
                  {data.ads.unmatched_fact_rows} rows ·{" "}
                  {data.ads.unmatched_totals.clicks} clicks
                </Text>
              </Paper>

              <Paper withBorder p="sm" radius="sm">
                <Text size="xs" c="dimmed">
                  Blank product_item_id
                </Text>
                <Text fw={700} size="md" className="pip-num">
                  {data.ads.blank_item_id_summary
                    ? formatAnalyticalValue(
                        data.ads.blank_item_id_summary.cost,
                        "currency",
                        adsCurrency,
                      )
                    : formatAnalyticalValue(0, "currency", adsCurrency)}
                </Text>
                <Text size="xs" c="dimmed">
                  {data.ads.blank_item_id_summary
                    ? `${data.ads.blank_item_id_summary.observation_rows} rows · ${data.ads.blank_item_id_summary.clicks} clicks`
                    : "0 rows observed"}
                </Text>
              </Paper>
            </SimpleGrid>

            {(data.ads.ambiguous_items.length > 0 ||
              data.ads.unmatched_items.length > 0) && (
              <Table.ScrollContainer minWidth={640}>
                <Table striped withTableBorder fz="xs">
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Identifier</Table.Th>
                      <Table.Th>Status</Table.Th>
                      <Table.Th ta="right">Offers</Table.Th>
                      <Table.Th ta="right">Rows</Table.Th>
                      <Table.Th ta="right">Clicks</Table.Th>
                      <Table.Th ta="right">Spend</Table.Th>
                      <Table.Th ta="right">Conv. Value</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {[
                      ...data.ads.ambiguous_items,
                      ...data.ads.unmatched_items,
                    ].map((item) => (
                      <Table.Tr
                        key={`${item.attribution_status}:${item.identifier}`}
                      >
                        <Table.Td ff="monospace" fw={600}>
                          {item.identifier}
                        </Table.Td>
                        <Table.Td>
                          <SemanticPill
                            tone={
                              item.attribution_status === "ambiguous"
                                ? "warn"
                                : "neutral"
                            }
                          >
                            {item.attribution_status}
                          </SemanticPill>
                        </Table.Td>
                        <Table.Td ta="right" className="pip-num">
                          {item.distinct_offers}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-num">
                          {item.observation_rows}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-num">
                          {item.clicks}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-num">
                          {formatAnalyticalValue(
                            item.cost,
                            "currency",
                            adsCurrency,
                          )}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-num">
                          {formatAnalyticalValue(
                            item.conversions_value,
                            "currency",
                            adsCurrency,
                          )}
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Table.ScrollContainer>
            )}
          </Stack>
        )}
      </Paper>

      {/* GSC Unresolved Product-Like URLs (STW-08) */}
      <Paper withBorder p="md" radius="md">
        <Group justify="space-between" align="center" wrap="wrap" mb="sm">
          <Box>
            <Title order={4} size="h5">
              GSC Unresolved Product-Like URLs
            </Title>
            <Text size="xs" c="dimmed">
              {data.gsc.availability === "configured"
                ? `Property ${data.gsc.property_code} · ${data.gsc.unresolved_product_url_count} unresolved product-like URLs (${data.gsc.unresolved_clicks} clicks, ${data.gsc.unresolved_impressions} impressions)`
                : `Status: ${data.gsc.availability}`}
            </Text>
          </Box>
          <Group gap="xs">
            <SemanticPill tone="neutral">
              {data.gsc.fallback_matching_enabled
                ? "Fallback matching enabled"
                : "Fallback matching disabled"}
            </SemanticPill>
            <SemanticPill
              tone={data.gsc.availability === "configured" ? "ok" : "neutral"}
            >
              {data.gsc.availability}
            </SemanticPill>
          </Group>
        </Group>

        {data.gsc.availability === "configured" && (
          <Stack gap="sm">
            <Alert
              variant="light"
              color="gray"
              icon={<Info size={16} aria-hidden="true" />}
            >
              <Text size="xs">
                Display-as-translated fallback matching remains disabled by
                policy. Matched URLs: {data.gsc.matched_url_count} · Recognized
                non-product URLs: {data.gsc.non_product_url_count} · Unresolved
                fact rows: {data.gsc.unresolved_fact_rows}.
              </Text>
            </Alert>

            {data.gsc.unresolved_urls.length === 0 ? (
              <Text size="xs" c="dimmed">
                No unresolved product-like URLs observed in this reporting
                window.
              </Text>
            ) : (
              <Table.ScrollContainer minWidth={640}>
                <Table striped withTableBorder fz="xs">
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Normalized Path</Table.Th>
                      <Table.Th ta="right">Rows</Table.Th>
                      <Table.Th ta="right">Clicks</Table.Th>
                      <Table.Th ta="right">Impressions</Table.Th>
                      <Table.Th>Explanation</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {data.gsc.unresolved_urls.slice(0, 20).map((u) => (
                      <Table.Tr key={u.raw_page_url}>
                        <Table.Td ff="monospace">{u.normalized_path}</Table.Td>
                        <Table.Td ta="right" className="pip-num">
                          {u.observation_rows}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-num">
                          {u.clicks}
                        </Table.Td>
                        <Table.Td ta="right" className="pip-num">
                          {u.impressions}
                        </Table.Td>
                        <Table.Td>
                          <Text size="xs" c="dimmed">
                            {u.explanation}
                          </Text>
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Table.ScrollContainer>
            )}
          </Stack>
        )}
      </Paper>
    </Stack>
  );
}
