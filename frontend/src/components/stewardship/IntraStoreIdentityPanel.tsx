import {
  Alert,
  Anchor,
  Box,
  Button,
  Code,
  Collapse,
  Group,
  Paper,
  SegmentedControl,
  SimpleGrid,
  Stack,
  Table,
  Text,
  Title,
} from "@mantine/core";
import { ChevronDown, ChevronUp, Info } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import type { IntraStoreDuplicateGroup } from "../../api/observability";
import {
  decodeHtmlEntities,
  formatAnalyticalValue,
} from "../../domain/analyticalFormat";
import { translateApiError } from "../../query/errorTranslation";
import { useIntraStoreIdentityDiagnosticsQuery } from "../../query/useStewardshipQueries";
import type { SemanticTone } from "../../theme/pipTheme";
import { AnalyticalState } from "../analytical/AnalyticalState";
import { SemanticPill } from "../analytical/SemanticPill";
import { ProductThumbnail } from "../products/ProductThumbnail";

export interface IntraStoreIdentityPanelProps {
  sourceCode: string | null;
  dateFrom: string;
  dateTo: string;
  ga4PropertyCode: string | null;
  adsAccountCode: string | null;
  buildProductDetailHref: (canonicalId: number) => string;
  buildProductsSearchHref: (q: string) => string;
}

function getPatternMeta(
  pattern: IntraStoreDuplicateGroup["structural_pattern"],
): { label: string; tone: SemanticTone } {
  if (pattern === "suspected_localization_anomaly") {
    return { label: "Suspected localization anomaly", tone: "warn" };
  }
  if (pattern === "duplicate_same_language_listing") {
    return { label: "Duplicate same-language listing", tone: "neutral" };
  }
  return { label: "Unclassified duplicate", tone: "neutral" };
}

export function IntraStoreIdentityPanel({
  sourceCode,
  dateFrom,
  dateTo,
  ga4PropertyCode,
  adsAccountCode,
  buildProductDetailHref,
  buildProductsSearchHref,
}: IntraStoreIdentityPanelProps) {
  const [identifierKind, setIdentifierKind] = useState<
    "all" | "sku" | "dcatalogo_id"
  >("sku");
  const [expandedKeys, setExpandedKeys] = useState<Record<string, boolean>>({});

  const query = useIntraStoreIdentityDiagnosticsQuery({
    sourceCode,
    identifierKind,
    dateFrom,
    dateTo,
    ga4Property: ga4PropertyCode,
    adsAccount: adsAccountCode,
    limit: 50,
    offset: 0,
    enabled: Boolean(sourceCode),
  });

  const data = query.data;
  const ga4Currency = data?.ga4_currency_code ?? "EUR";
  const adsCurrency = data?.ads_currency_code ?? "EUR";

  const toggleGroup = (key: string) => {
    setExpandedKeys((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  return (
    <Stack gap="md">
      <Paper withBorder p="md" radius="md">
        <Group justify="space-between" align="flex-start" wrap="wrap" gap="sm">
          <Box>
            <Title order={3} size="h4">
              Intra-Store Catalogue Identity Diagnostics
            </Title>
            <Text size="sm" c="dimmed" mt={4}>
              Source-scoped duplicate SKU and external catalogue identifier (
              <Code>dcatalogo_id</Code>) collisions within{" "}
              <Code>{sourceCode ?? "—"}</Code>. WooCommerce{" "}
              <Code>external_id</Code> is unique per store by schema constraint
              and is never interchangeable with <Code>dcatalogo_id</Code> or
              internal canonical IDs.
            </Text>
          </Box>
          <SegmentedControl
            size="xs"
            aria-label="Filter duplicate identifier kind"
            value={identifierKind}
            onChange={(val) =>
              setIdentifierKind(val as "all" | "sku" | "dcatalogo_id")
            }
            data={[
              { label: "Duplicate SKUs", value: "sku" },
              { label: "Duplicate dcatalogo_id", value: "dcatalogo_id" },
              { label: "All", value: "all" },
            ]}
          />
        </Group>

        <Alert
          mt="sm"
          variant="light"
          color="blue"
          icon={<Info size={16} aria-hidden="true" />}
          title="Read-only diagnosis vs. upstream resolution"
        >
          <Text size="xs">
            PIP does not automatically merge, suppress, or reassign intra-store
            product identities. Duplicate SKU groups remain explicitly{" "}
            <Code>ambiguous</Code> across GA4 and Google Ads until resolved
            upstream in WooCommerce/WPML and re-ingested.
          </Text>
        </Alert>
      </Paper>

      {query.isLoading ? (
        <AnalyticalState
          kind="loading"
          title="Loading intra-store identity diagnostics…"
          description="Inspecting duplicate SKUs, dcatalogo_id collisions, and windowed attribution withholding."
        />
      ) : query.isError ? (
        <AnalyticalState
          kind="error"
          title="Could not load intra-store identity diagnostics"
          error={translateApiError(query.error)}
          actionLabel="Retry"
          onAction={() => void query.refetch()}
        />
      ) : !data ? (
        <AnalyticalState
          kind="empty"
          title="Select a store to inspect intra-store identity quality"
          description="Choose an authorized store in the workspace header."
        />
      ) : (
        <>
          <SimpleGrid cols={{ base: 2, sm: 3, lg: 6 }} spacing="sm">
            <Paper withBorder p="sm" radius="md">
              <Text size="xs" c="dimmed">
                Duplicate SKU groups
              </Text>
              <Text fw={700} size="lg" className="pip-num">
                {data.duplicate_sku_group_count}
              </Text>
              <Text size="xs" c="dimmed">
                {data.duplicate_sku_product_count} source products
              </Text>
            </Paper>
            <Paper withBorder p="sm" radius="md">
              <Text size="xs" c="dimmed">
                Duplicate dcatalogo_id
              </Text>
              <Text fw={700} size="lg" className="pip-num">
                {data.duplicate_dcatalogo_id_group_count}
              </Text>
              <Text size="xs" c="dimmed">
                {data.duplicate_dcatalogo_id_product_count} source products
              </Text>
            </Paper>
            <Paper withBorder p="sm" radius="md">
              <Text size="xs" c="dimmed">
                WooCommerce external_id
              </Text>
              <Text fw={700} size="lg" className="pip-num">
                {data.duplicate_external_id_groups}
              </Text>
              <Text size="xs" c="dimmed">
                Unique constraint enforced
              </Text>
            </Paper>
            <Paper withBorder p="sm" radius="md">
              <Text size="xs" c="dimmed">
                Suspected localization
              </Text>
              <Text fw={700} size="lg" className="pip-num">
                {data.suspected_localization_anomaly_groups}
              </Text>
              <Text size="xs" c="dimmed">
                {data.duplicate_same_language_groups} same-language dupes
              </Text>
            </Paper>
            <Paper withBorder p="sm" radius="md">
              <Text size="xs" c="dimmed">
                GA4 withheld revenue
              </Text>
              <Text fw={700} size="lg" className="pip-num">
                {formatAnalyticalValue(
                  data.total_ga4_withheld_revenue,
                  "currency",
                  ga4Currency,
                )}
              </Text>
              <Text size="xs" c="dimmed">
                {data.ga4_property_code ?? "No GA4 bound"}
              </Text>
            </Paper>
            <Paper withBorder p="sm" radius="md">
              <Text size="xs" c="dimmed">
                Ads withheld spend
              </Text>
              <Text fw={700} size="lg" className="pip-num">
                {formatAnalyticalValue(
                  data.total_ads_withheld_cost,
                  "currency",
                  adsCurrency,
                )}
              </Text>
              <Text size="xs" c="dimmed">
                {data.ads_account_code ?? "No Ads bound"}
              </Text>
            </Paper>
          </SimpleGrid>

          {data.groups.length === 0 ? (
            <AnalyticalState
              kind="empty"
              title="No intra-store duplicate identifier groups detected"
              description={`All ${data.total_source_products} source products in ${data.source_code} have unique values for the selected identifier filter.`}
            />
          ) : (
            <Stack gap="sm">
              {data.groups.map((group) => {
                const groupKey = `${group.identifier_kind}:${group.normalized_value}`;
                const expanded = Boolean(expandedKeys[groupKey]);
                const patternMeta = getPatternMeta(group.structural_pattern);
                return (
                  <Paper key={groupKey} withBorder p="sm" radius="md">
                    <Group
                      justify="space-between"
                      align="flex-start"
                      wrap="wrap"
                      gap="sm"
                    >
                      <Stack gap={4}>
                        <Group gap="xs" wrap="wrap">
                          <SemanticPill
                            tone={
                              group.identifier_kind === "sku"
                                ? "warn"
                                : "neutral"
                            }
                          >
                            {group.identifier_kind === "sku"
                              ? "SKU"
                              : "dcatalogo_id"}
                          </SemanticPill>
                          <Text fw={700} size="sm" ff="monospace">
                            {group.normalized_value}
                          </Text>
                          <SemanticPill tone={patternMeta.tone}>
                            {patternMeta.label}
                          </SemanticPill>
                          {group.co_occurring_identifier_kinds.length > 0 && (
                            <SemanticPill tone="neutral">
                              Also collides on{" "}
                              {group.co_occurring_identifier_kinds.join(", ")}
                            </SemanticPill>
                          )}
                        </Group>
                        <Text size="xs" c="dimmed">
                          {group.member_count} records (
                          {group.in_stock_member_count} in stock)
                          {group.identifier_kind === "sku" && (
                            <>
                              {" · "}GA4 withheld:{" "}
                              <strong>
                                {formatAnalyticalValue(
                                  group.attribution_impact.ga4_withheld_revenue,
                                  "currency",
                                  ga4Currency,
                                )}
                              </strong>{" "}
                              ({group.attribution_impact.ga4_items_purchased}{" "}
                              purch,{" "}
                              {group.attribution_impact.ga4_ambiguous_fact_rows}{" "}
                              rows)
                              {" · "}Ads withheld:{" "}
                              <strong>
                                {formatAnalyticalValue(
                                  group.attribution_impact.ads_withheld_cost,
                                  "currency",
                                  adsCurrency,
                                )}
                              </strong>{" "}
                              ({group.attribution_impact.ads_distinct_offers}{" "}
                              offers, {group.attribution_impact.ads_clicks}{" "}
                              clicks)
                            </>
                          )}
                        </Text>
                      </Stack>
                      <Group gap="xs">
                        {group.identifier_kind === "sku" && (
                          <Anchor
                            component={Link}
                            to={buildProductsSearchHref(group.normalized_value)}
                            size="xs"
                          >
                            View in Explorer
                          </Anchor>
                        )}
                        <Button
                          size="xs"
                          variant="light"
                          onClick={() => toggleGroup(groupKey)}
                          aria-expanded={expanded}
                          rightSection={
                            expanded ? (
                              <ChevronUp size={14} aria-hidden="true" />
                            ) : (
                              <ChevronDown size={14} aria-hidden="true" />
                            )
                          }
                        >
                          {expanded ? "Hide evidence" : "Inspect members"}
                        </Button>
                      </Group>
                    </Group>

                    <Collapse in={expanded}>
                      <Stack gap="xs" mt="sm">
                        <Text size="xs" c="dimmed">
                          {group.pattern_explanation}
                        </Text>
                        <Table.ScrollContainer minWidth={780}>
                          <Table
                            striped
                            highlightOnHover
                            withTableBorder
                            fz="xs"
                          >
                            <Table.Thead>
                              <Table.Tr>
                                <Table.Th>Product</Table.Th>
                                <Table.Th>IDs</Table.Th>
                                <Table.Th>Status / Stock</Table.Th>
                                <Table.Th>Translation Map</Table.Th>
                                <Table.Th>Aliases</Table.Th>
                                <Table.Th>Decisions</Table.Th>
                              </Table.Tr>
                            </Table.Thead>
                            <Table.Tbody>
                              {group.members.map((m) => (
                                <Table.Tr key={m.source_product_id}>
                                  <Table.Td>
                                    <Group gap="xs" wrap="nowrap">
                                      <ProductThumbnail
                                        src={m.primary_thumbnail_url}
                                        alt={decodeHtmlEntities(m.title)}
                                        size={32}
                                      />
                                      <Box miw={0}>
                                        <Anchor
                                          component={Link}
                                          to={buildProductDetailHref(
                                            m.canonical_product_id,
                                          )}
                                          size="xs"
                                          fw={600}
                                          lineClamp={1}
                                        >
                                          {decodeHtmlEntities(m.title)}
                                        </Anchor>
                                        {m.permalink && (
                                          <Text
                                            size="xs"
                                            c="dimmed"
                                            lineClamp={1}
                                            ff="monospace"
                                          >
                                            {m.permalink}
                                          </Text>
                                        )}
                                      </Box>
                                    </Group>
                                  </Table.Td>
                                  <Table.Td>
                                    <Stack gap={2}>
                                      <Text size="xs" ff="monospace">
                                        sp#{m.source_product_id} · cp#
                                        {m.canonical_product_id}
                                      </Text>
                                      <Text size="xs" c="dimmed" ff="monospace">
                                        ext:{m.external_id}
                                        {m.dcatalogo_id
                                          ? ` · dcat:${m.dcatalogo_id}`
                                          : ""}
                                      </Text>
                                    </Stack>
                                  </Table.Td>
                                  <Table.Td>
                                    <Stack gap={2}>
                                      <SemanticPill
                                        tone={
                                          m.stock_status === "instock"
                                            ? "ok"
                                            : "neutral"
                                        }
                                      >
                                        {m.stock_quantity !== null
                                          ? `${m.stock_status} (${m.stock_quantity})`
                                          : m.stock_status}
                                      </SemanticPill>
                                      <Text size="xs" c="dimmed">
                                        {m.status}
                                        {m.language_code
                                          ? ` · lang:${m.language_code}`
                                          : ""}
                                      </Text>
                                    </Stack>
                                  </Table.Td>
                                  <Table.Td>
                                    {m.translation_map_size > 0 ? (
                                      <Text size="xs" ff="monospace">
                                        {m.translation_map_size} lang
                                        {m.translation_map_size === 1
                                          ? ""
                                          : "s"}
                                        :{" "}
                                        {m.translation_map_languages.join(", ")}
                                      </Text>
                                    ) : (
                                      <Text size="xs" c="dimmed">
                                        None
                                      </Text>
                                    )}
                                  </Table.Td>
                                  <Table.Td className="pip-num">
                                    {m.active_alias_count}
                                  </Table.Td>
                                  <Table.Td className="pip-num">
                                    {m.reconciliation_decision_count}
                                  </Table.Td>
                                </Table.Tr>
                              ))}
                            </Table.Tbody>
                          </Table>
                        </Table.ScrollContainer>
                      </Stack>
                    </Collapse>
                  </Paper>
                );
              })}
            </Stack>
          )}
        </>
      )}
    </Stack>
  );
}
