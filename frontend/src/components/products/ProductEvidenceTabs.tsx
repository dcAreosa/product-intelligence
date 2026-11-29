import {
  Box,
  Button,
  Divider,
  Paper,
  Stack,
  Table,
  Tabs,
  Text,
  Title,
} from "@mantine/core";
import { ExternalLink, Globe, LineChart, ShieldAlert } from "lucide-react";
import { Suspense, lazy } from "react";
import { Link } from "react-router";
import type {
  AnalyticalQuality,
  SourceProductMember,
  UnifiedProductDetail,
  UnifiedProductPerformance,
} from "../../api/intelligence";
import {
  decodeHtmlEntities,
  formatAnalyticalValue,
  formatStockStatusLabel,
  getStockStatusTone,
} from "../../domain/analyticalFormat";
import type { StoreCapabilities } from "../../domain/capabilities";
import { AnalyticalState } from "../analytical/AnalyticalState";
import { SemanticPill } from "../analytical/SemanticPill";

const LazyProductTrendCharts = lazy(() => import("./ProductTrendCharts"));

function getMatchKindMeta(matchKind: string): {
  label: string;
  tone: "ok" | "accent" | "warn" | "neutral";
} {
  if (matchKind === "wpml_translation") {
    return { label: "Genuine WPML translation", tone: "ok" };
  }
  if (matchKind === "direct_permalink") {
    return { label: "Primary permalink", tone: "accent" };
  }
  if (matchKind === "wpml_display_fallback") {
    return { label: "WPML display fallback", tone: "warn" };
  }
  return { label: matchKind, tone: "neutral" };
}

export interface ProductEvidenceTabsProps {
  detail: UnifiedProductDetail;
  activeMember: SourceProductMember;
  selectedStoreCode: string;
  isSingleMemberScope: boolean;
  capabilities: StoreCapabilities;
  performance: UnifiedProductPerformance | undefined;
  isPerformancePending: boolean;
  quality: AnalyticalQuality | null;
  adsCurrencyMismatch: boolean;
  buildMemberStoreHref: (member: SourceProductMember) => string;
}

export function ProductEvidenceTabs({
  detail,
  activeMember,
  selectedStoreCode,
  isSingleMemberScope,
  capabilities,
  performance,
  isPerformancePending,
  quality,
  adsCurrencyMismatch,
  buildMemberStoreHref,
}: ProductEvidenceTabsProps) {
  const hasTelemetry = capabilities.channels.hasAnyTelemetry;
  const defaultTab = hasTelemetry ? "trends" : "wpml";
  const adsCurrency = performance?.ads?.currency_code ?? activeMember.currency;

  const visibleLocalizedUrls = isSingleMemberScope
    ? detail.localized_urls.filter(
        (u) => u.source_product_id === activeMember.source_product_id,
      )
    : detail.localized_urls;

  return (
    <Tabs defaultValue={defaultTab} keepMounted={false}>
      <Tabs.List>
        {hasTelemetry && (
          <Tabs.Tab value="trends" leftSection={<LineChart size={14} />}>
            Performance Trends
          </Tabs.Tab>
        )}
        <Tabs.Tab value="wpml" leftSection={<Globe size={14} />}>
          WPML &amp; Localized URLs ({visibleLocalizedUrls.length})
        </Tabs.Tab>
        <Tabs.Tab value="caveats" leftSection={<ShieldAlert size={14} />}>
          Identity, Caveats &amp; Feeds
        </Tabs.Tab>
      </Tabs.List>

      {hasTelemetry && (
        <Tabs.Panel value="trends" pt="md">
          {isPerformancePending ? (
            <AnalyticalState
              kind="loading"
              title="Loading daily channel trends…"
              description="Fetching daily Organic Search, Behavioral, and Paid Shopping observations."
            />
          ) : performance ? (
            <Suspense
              fallback={
                <AnalyticalState
                  kind="loading"
                  title="Loading trend visualizations…"
                  description="Preparing daily chart views and accessible data tables."
                />
              }
            >
              <LazyProductTrendCharts
                performance={performance}
                capabilities={capabilities}
              />
            </Suspense>
          ) : (
            <AnalyticalState
              kind="empty"
              title="Performance trends unavailable"
              description="Resolve the channel performance error above to view daily trend charts."
            />
          )}
        </Tabs.Panel>
      )}

      <Tabs.Panel value="wpml" pt="md">
        <Stack gap="md">
          <Paper withBorder p="md">
            <Stack gap="xs">
              <Title order={3} size="h4">
                Localized URLs &amp; WPML Match Provenance
              </Title>
              <Text size="xs" c="dimmed">
                {isSingleMemberScope
                  ? `Showing localized URLs linked to selected member #${activeMember.external_id} (${activeMember.sku ?? "NO-SKU"}). Genuine WPML translations are distinguished from display fallbacks.`
                  : "Distinguishes genuine WPML translations from display fallbacks and direct permalinks. WPML translations share physical stock."}
              </Text>

              {visibleLocalizedUrls.length === 0 ? (
                <Text size="xs" c="dimmed">
                  No localized URLs recorded for this product scope.
                </Text>
              ) : (
                <Box
                  tabIndex={0}
                  role="region"
                  aria-label="WPML localized URLs table"
                  style={{ overflowX: "auto" }}
                >
                  <Table striped verticalSpacing="xs" horizontalSpacing="sm">
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>Lang</Table.Th>
                        <Table.Th>Match Kind</Table.Th>
                        <Table.Th>Normalized Path</Table.Th>
                        <Table.Th>Verification</Table.Th>
                        <Table.Th>Provenance</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {visibleLocalizedUrls.map((u, idx) => {
                        const meta = getMatchKindMeta(u.match_kind);
                        return (
                          <Table.Tr
                            key={`${u.language_code}-${u.normalized_path}-${u.match_kind}-${idx}`}
                          >
                            <Table.Td ff="monospace">
                              {u.language_code}
                            </Table.Td>
                            <Table.Td>
                              <SemanticPill tone={meta.tone}>
                                {meta.label}
                              </SemanticPill>
                            </Table.Td>
                            <Table.Td ff="monospace">
                              <Text size="xs" ff="monospace">
                                {u.normalized_path}
                              </Text>
                            </Table.Td>
                            <Table.Td>
                              <Text size="xs" c="dimmed">
                                {u.verification_method}
                              </Text>
                            </Table.Td>
                            <Table.Td>
                              <Text size="xs" c="dimmed">
                                {u.provenance}
                              </Text>
                            </Table.Td>
                          </Table.Tr>
                        );
                      })}
                    </Table.Tbody>
                  </Table>
                </Box>
              )}
            </Stack>
          </Paper>

          {performance && performance.gsc.language_breakdown.length > 0 && (
            <Paper withBorder p="md">
              <Stack gap="xs">
                <Title order={3} size="h4">
                  Observed GSC Breakdown by Language
                </Title>
                <Box
                  tabIndex={0}
                  role="region"
                  aria-label="GSC language breakdown table"
                  style={{ overflowX: "auto" }}
                >
                  <Table striped verticalSpacing="xs" horizontalSpacing="sm">
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>Language</Table.Th>
                        <Table.Th>Translation Status</Table.Th>
                        <Table.Th ta="right">Clicks</Table.Th>
                        <Table.Th ta="right">Impressions</Table.Th>
                        <Table.Th ta="right">CTR</Table.Th>
                        <Table.Th ta="right">Avg Pos.</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {performance.gsc.language_breakdown.map((row) => (
                        <Table.Tr key={row.language_code}>
                          <Table.Td ff="monospace">
                            {row.language_code}
                          </Table.Td>
                          <Table.Td>
                            <SemanticPill
                              tone={row.is_fallback_only ? "warn" : "ok"}
                            >
                              {row.is_fallback_only
                                ? "Fallback only"
                                : "Genuine translation"}
                            </SemanticPill>
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            {formatAnalyticalValue(row.clicks, "count")}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            {formatAnalyticalValue(row.impressions, "count")}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            {formatAnalyticalValue(row.ctr, "ratio")}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            {formatAnalyticalValue(row.avg_position, "rank")}
                          </Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </Box>
              </Stack>
            </Paper>
          )}
        </Stack>
      </Tabs.Panel>

      <Tabs.Panel value="caveats" pt="md">
        <Stack gap="md">
          <Paper withBorder p="md">
            <Stack gap="xs">
              <Title order={3} size="h4">
                Confirmed Canonical Members ({detail.confirmed_members.length})
              </Title>
              <Text size="xs" c="dimmed">
                Channel performance is strictly isolated to the active store (
                <strong>{selectedStoreCode}</strong>). Confirmed listings from
                other authorized stores can be inspected in their owning store.
              </Text>
              <Box
                tabIndex={0}
                role="region"
                aria-label="Confirmed canonical members table"
                style={{ overflowX: "auto" }}
              >
                <Table striped verticalSpacing="xs" horizontalSpacing="sm">
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Store</Table.Th>
                      <Table.Th>External ID</Table.Th>
                      <Table.Th>SKU</Table.Th>
                      <Table.Th>Title</Table.Th>
                      <Table.Th ta="right">Snapshot Price</Table.Th>
                      <Table.Th>Snapshot Stock</Table.Th>
                      <Table.Th ta="right">Scope</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {detail.confirmed_members.map((m) => {
                      const isActiveStore = m.source_code === selectedStoreCode;
                      const isSelectedRow =
                        isSingleMemberScope &&
                        m.source_product_id === activeMember.source_product_id;
                      return (
                        <Table.Tr key={m.source_product_id}>
                          <Table.Td>
                            <SemanticPill
                              tone={isActiveStore ? "accent" : "neutral"}
                            >
                              {m.source_code}
                            </SemanticPill>
                          </Table.Td>
                          <Table.Td ff="monospace">#{m.external_id}</Table.Td>
                          <Table.Td ff="monospace">
                            {m.sku ?? "NO-SKU"}
                          </Table.Td>
                          <Table.Td>{decodeHtmlEntities(m.title)}</Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            {formatAnalyticalValue(
                              m.price_amount,
                              "currency",
                              m.currency,
                            )}
                          </Table.Td>
                          <Table.Td>
                            <SemanticPill
                              tone={getStockStatusTone(m.stock_status)}
                            >
                              {formatStockStatusLabel(
                                m.stock_status,
                                m.stock_quantity,
                              )}
                            </SemanticPill>
                          </Table.Td>
                          <Table.Td ta="right">
                            {isSelectedRow ? (
                              <SemanticPill tone="ok">Selected</SemanticPill>
                            ) : isActiveStore ? (
                              <Button
                                component={Link}
                                to={buildMemberStoreHref(m)}
                                size="compact-xs"
                                variant="default"
                              >
                                Inspect member
                              </Button>
                            ) : (
                              <Button
                                component={Link}
                                to={buildMemberStoreHref(m)}
                                size="compact-xs"
                                variant="default"
                                rightSection={<ExternalLink size={12} />}
                              >
                                Open in {m.source_code}
                              </Button>
                            )}
                          </Table.Td>
                        </Table.Tr>
                      );
                    })}
                  </Table.Tbody>
                </Table>
              </Box>
            </Stack>
          </Paper>

          {performance?.ads && performance.ads.feed_breakdown.length > 0 && (
            <Paper withBorder p="md">
              <Stack gap="xs">
                <Title order={3} size="h4">
                  Google Ads Shopping Feed Breakdown
                </Title>
                <Box
                  tabIndex={0}
                  role="region"
                  aria-label="Google Ads feed breakdown table"
                  style={{ overflowX: "auto" }}
                >
                  <Table striped verticalSpacing="xs" horizontalSpacing="sm">
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>Merchant ID</Table.Th>
                        <Table.Th>Language</Table.Th>
                        <Table.Th>Feed Label</Table.Th>
                        <Table.Th ta="right">Clicks</Table.Th>
                        <Table.Th ta="right">Spend</Table.Th>
                        <Table.Th ta="right">Conv. Value</Table.Th>
                        <Table.Th ta="right">ROAS</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {performance.ads.feed_breakdown.map((f, idx) => (
                        <Table.Tr
                          key={`${f.merchant_id}-${f.product_language}-${f.product_feed_label}-${idx}`}
                        >
                          <Table.Td ff="monospace">{f.merchant_id}</Table.Td>
                          <Table.Td ff="monospace">
                            {f.product_language}
                          </Table.Td>
                          <Table.Td ff="monospace">
                            {f.product_feed_label}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            {formatAnalyticalValue(f.clicks, "count")}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            {adsCurrencyMismatch
                              ? "Withheld"
                              : formatAnalyticalValue(
                                  f.cost,
                                  "currency",
                                  adsCurrency,
                                  true,
                                )}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            {adsCurrencyMismatch
                              ? "Withheld"
                              : formatAnalyticalValue(
                                  f.conversion_value,
                                  "currency",
                                  adsCurrency,
                                  true,
                                )}
                          </Table.Td>
                          <Table.Td ta="right" className="pip-tabular">
                            {formatAnalyticalValue(f.roas, "roas")}
                          </Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </Box>
              </Stack>
            </Paper>
          )}

          {quality && (
            <Paper withBorder p="md">
              <Stack gap="xs">
                <Title order={3} size="h4">
                  Quality Warnings &amp; Grain Limitations
                </Title>
                {quality.warnings.length > 0 && (
                  <Stack gap={2}>
                    <Text size="xs" fw={600}>
                      Warnings
                    </Text>
                    {quality.warnings.map((w) => (
                      <Text key={w} size="xs" c="dimmed">
                        • {w}
                      </Text>
                    ))}
                  </Stack>
                )}
                {quality.ambiguous_identity_notes.length > 0 && (
                  <>
                    <Divider />
                    <Stack gap={2}>
                      <Text size="xs" fw={600}>
                        Ambiguous Identity Notes
                      </Text>
                      {quality.ambiguous_identity_notes.map((n) => (
                        <Text key={n} size="xs" c="dimmed">
                          • {n}
                        </Text>
                      ))}
                    </Stack>
                  </>
                )}
                {quality.grain_limitations.length > 0 && (
                  <>
                    <Divider />
                    <Stack gap={2}>
                      <Text size="xs" fw={600}>
                        Grain Limitations
                      </Text>
                      {quality.grain_limitations.map((g) => (
                        <Text key={g} size="xs" c="dimmed">
                          • {g}
                        </Text>
                      ))}
                    </Stack>
                  </>
                )}
              </Stack>
            </Paper>
          )}
        </Stack>
      </Tabs.Panel>
    </Tabs>
  );
}
