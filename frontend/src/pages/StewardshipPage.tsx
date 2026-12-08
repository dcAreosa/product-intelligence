import {
  Anchor,
  Box,
  Button,
  Code,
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
  Title,
  useComputedColorScheme,
} from "@mantine/core";
import { ArrowLeft, ChevronDown, ChevronUp, Search, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useOutletContext } from "react-router";
import type { CandidateStatus, MatchCandidateItem } from "../api/observability";
import { AnalyticalState } from "../components/analytical/AnalyticalState";
import { SemanticPill } from "../components/analytical/SemanticPill";
import type { PipShellOutletContext } from "../components/layout/PipAppShell";
import { ProductThumbnail } from "../components/products/ProductThumbnail";
import { AttributionQualityPanel } from "../components/stewardship/AttributionQualityPanel";
import { CandidateCliHelper } from "../components/stewardship/CandidateCliHelper";
import { IntraStoreIdentityPanel } from "../components/stewardship/IntraStoreIdentityPanel";
import { ReconciliationDecisionsPanel } from "../components/stewardship/ReconciliationDecisionsPanel";
import {
  decodeHtmlEntities,
  formatAnalyticalValue,
  formatIngestionTimestamp,
} from "../domain/analyticalFormat";
import { resolveBoundProperty } from "../domain/capabilities";
import { translateApiError } from "../query/errorTranslation";
import {
  useAdsImportsQuery,
  useGa4ImportsQuery,
  useGscImportsQuery,
} from "../query/useChannelQueries";
import {
  useIngestionRunsQuery,
  useIngestionSourcesQuery,
  useMatchCandidatesPageQuery,
  useReconciliationSummaryQuery,
} from "../query/useStewardshipQueries";
import type { UrlCandidateStatus } from "../routing/urlState";
import { type SemanticTone, getSemanticToneColors } from "../theme/pipTheme";

function getIngestionTone(status: string | null | undefined): SemanticTone {
  if (status === "succeeded") return "ok";
  if (status === "failed") return "danger";
  if (status === "running") return "warn";
  return "neutral";
}

function getCandidateTone(status: CandidateStatus): SemanticTone {
  if (status === "pending") return "warn";
  if (status === "accepted") return "ok";
  if (status === "rejected") return "danger";
  return "neutral";
}

function summarizeEvidenceEntries(
  evidence: Record<string, unknown>,
): Array<{ key: string; value: string; isFixture?: boolean }> {
  const entries: Array<{ key: string; value: string; isFixture?: boolean }> =
    [];
  for (const [k, v] of Object.entries(evidence)) {
    if (v === null || v === undefined) continue;
    if (k === "synthetic_demo" && v === true) {
      entries.push({
        key: "fixture",
        value: "Synthetic demo",
        isFixture: true,
      });
      continue;
    }
    if (
      typeof v === "string" ||
      typeof v === "number" ||
      typeof v === "boolean"
    ) {
      entries.push({ key: k, value: String(v) });
    } else if (Array.isArray(v)) {
      entries.push({ key: k, value: v.map(String).join(", ") });
    }
  }
  return entries.slice(0, 6);
}

export function StewardshipPage() {
  const { capabilities, urlState, setPageProvenance } =
    useOutletContext<PipShellOutletContext>();
  const location = useLocation();
  const { state, updateUrlState, buildHref, returnOrigin } = urlState;

  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";
  const linkColor = dark ? "#93c5fd" : "#1d4ed8";
  const dangerColors = getSemanticToneColors("danger", dark);

  const [stewardshipTab, setStewardshipTab] = useState<
    "overview" | "intra-store" | "attribution" | "decisions"
  >("overview");
  const [runsFilter, setRunsFilter] = useState<"all" | "issues">("all");
  const [showChannelImports, setShowChannelImports] = useState(false);
  const [expandedEvidenceIds, setExpandedEvidenceIds] = useState<
    Record<number, boolean>
  >({});

  // Debounced candidate search draft synchronized from URL state
  const [searchDraft, setSearchDraft] = useState(state.q);
  const debounceRef = useRef<number | null>(null);
  useEffect(() => {
    setSearchDraft(state.q);
  }, [state.q]);
  useEffect(() => {
    return () => {
      if (debounceRef.current !== null) {
        window.clearTimeout(debounceRef.current);
      }
    };
  }, []);

  // Controlled confidence & rule inputs
  const [minConfDraft, setMinConfDraft] = useState(state.minConfidence ?? "");
  const [maxConfDraft, setMaxConfDraft] = useState(state.maxConfidence ?? "");
  const [ruleDraft, setRuleDraft] = useState(state.ruleName ?? "");

  useEffect(() => {
    setMinConfDraft(state.minConfidence ?? "");
    setMaxConfDraft(state.maxConfidence ?? "");
    setRuleDraft(state.ruleName ?? "");
  }, [state.minConfidence, state.maxConfidence, state.ruleName]);

  const sourcesQuery = useIngestionSourcesQuery(true);
  const runsQuery = useIngestionRunsQuery(25, true);
  const reconSummaryQuery = useReconciliationSummaryQuery(true);

  const pageSize =
    state.pageSize === 10 || state.pageSize === 25 || state.pageSize === 50
      ? state.pageSize
      : 25;
  const offset = Math.max(0, (state.page - 1) * pageSize);

  const candidatesQuery = useMatchCandidatesPageQuery({
    status: state.candStatus ?? "",
    sourcePair: state.sourcePair,
    ruleName: state.ruleName,
    minConfidence: state.minConfidence,
    maxConfidence: state.maxConfidence,
    q: state.q,
    limit: pageSize,
    offset,
    enabled: true,
  });

  // On-demand channel import runs for the active store's bound properties
  const boundGsc = useMemo(
    () => resolveBoundProperty(capabilities.channels.gsc, state.gscProperty),
    [capabilities.channels.gsc, state.gscProperty],
  );
  const boundGa4 = useMemo(
    () => resolveBoundProperty(capabilities.channels.ga4, state.ga4Property),
    [capabilities.channels.ga4, state.ga4Property],
  );
  const boundAds = useMemo(
    () => resolveBoundProperty(capabilities.channels.ads, state.adsAccount),
    [capabilities.channels.ads, state.adsAccount],
  );

  const gscImportsQuery = useGscImportsQuery(
    boundGsc.active?.property_code ?? null,
    showChannelImports && Boolean(boundGsc.active),
  );
  const ga4ImportsQuery = useGa4ImportsQuery(
    boundGa4.active?.property_code ?? null,
    showChannelImports && Boolean(boundGa4.active),
  );
  const adsImportsQuery = useAdsImportsQuery(
    boundAds.active?.property_code ?? null,
    showChannelImports && Boolean(boundAds.active),
  );

  useEffect(() => {
    const latestFetch = Math.max(
      sourcesQuery.dataUpdatedAt || 0,
      runsQuery.dataUpdatedAt || 0,
      reconSummaryQuery.dataUpdatedAt || 0,
      candidatesQuery.dataUpdatedAt || 0,
    );
    const latestRunAt =
      runsQuery.data?.[0]?.finished_at ??
      runsQuery.data?.[0]?.started_at ??
      null;
    setPageProvenance({
      scopeLabel: "Data Stewardship (Read-Only)",
      lastApiFetchAt: latestFetch > 0 ? latestFetch : null,
      lastSourceIngestionAt:
        latestRunAt ?? capabilities.selectedSource?.last_import_at ?? null,
    });
  }, [
    sourcesQuery.dataUpdatedAt,
    runsQuery.dataUpdatedAt,
    runsQuery.data,
    reconSummaryQuery.dataUpdatedAt,
    candidatesQuery.dataUpdatedAt,
    capabilities.selectedSource?.last_import_at,
    setPageProvenance,
  ]);

  const currentStewardshipHref = `${location.pathname}${location.search}`;
  const stewardshipReturnState = useMemo(
    () => ({
      returnTo: currentStewardshipHref,
      returnLabel: "Data Stewardship",
    }),
    [currentStewardshipHref],
  );

  const sourcePairOptions = useMemo(() => {
    const sources = sourcesQuery.data ?? [];
    const pairs: Array<{ value: string; label: string }> = [];
    for (let i = 0; i < sources.length; i++) {
      for (let j = i + 1; j < sources.length; j++) {
        const a = sources[i];
        const b = sources[j];
        if (!a || !b) continue;
        pairs.push({
          value: `${a.code}:${b.code}`,
          label: `${a.code} ↔ ${b.code}`,
        });
      }
    }
    return pairs;
  }, [sourcesQuery.data]);

  const failedSourcesCount = useMemo(
    () =>
      (sourcesQuery.data ?? []).filter((s) => s.last_run_status === "failed")
        .length,
    [sourcesQuery.data],
  );

  const issueRuns = useMemo(
    () =>
      (runsQuery.data ?? []).filter(
        (r) => r.status !== "succeeded" || r.records_rejected > 0,
      ),
    [runsQuery.data],
  );

  const visibleRuns =
    runsFilter === "issues" ? issueRuns : (runsQuery.data ?? []);

  const handleSearchChange = (val: string) => {
    setSearchDraft(val);
    if (debounceRef.current !== null) window.clearTimeout(debounceRef.current);
    const trimmed = val.trim();
    debounceRef.current = window.setTimeout(() => {
      debounceRef.current = null;
      if (trimmed !== state.q) {
        updateUrlState({ q: trimmed, page: 1 }, { replace: true });
      }
    }, 300);
  };

  const applyAdvancedCandidateFilters = () => {
    const cleanMin = minConfDraft.trim() || null;
    const cleanMax = maxConfDraft.trim() || null;
    const cleanRule = ruleDraft.trim() || null;
    updateUrlState({
      minConfidence: cleanMin,
      maxConfidence: cleanMax,
      ruleName: cleanRule,
      page: 1,
    });
  };

  const hasCandidateFilters = Boolean(
    state.candStatus ||
    state.sourcePair ||
    state.ruleName ||
    state.minConfidence ||
    state.maxConfidence ||
    state.q,
  );

  const toggleEvidence = (id: number) => {
    setExpandedEvidenceIds((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const totalCandidates = candidatesQuery.data?.total ?? 0;
  const pageItems: MatchCandidateItem[] = candidatesQuery.data?.items ?? [];
  const totalPages = Math.max(1, Math.ceil(totalCandidates / pageSize));
  const rangeStart = totalCandidates === 0 ? 0 : offset + 1;
  const rangeEnd = Math.min(totalCandidates, offset + pageItems.length);

  const fatalError =
    sourcesQuery.isError &&
    runsQuery.isError &&
    reconSummaryQuery.isError &&
    candidatesQuery.isError
      ? translateApiError(sourcesQuery.error)
      : null;

  if (fatalError) {
    return (
      <AnalyticalState
        kind="error"
        title={fatalError.title}
        error={fatalError}
        actionLabel="Retry stewardship queries"
        onAction={() => {
          void sourcesQuery.refetch();
          void runsQuery.refetch();
          void reconSummaryQuery.refetch();
          void candidatesQuery.refetch();
        }}
      />
    );
  }

  return (
    <Stack gap="md">
      {/* Header */}
      <Group justify="space-between" align="center" wrap="wrap" gap="xs">
        <Group gap="xs" align="center" wrap="wrap">
          {returnOrigin.returnTo && (
            <Button
              component={Link}
              to={returnOrigin.returnTo}
              size="xs"
              variant="subtle"
              leftSection={<ArrowLeft size={14} />}
            >
              Back to {returnOrigin.returnLabel ?? "Previous View"}
            </Button>
          )}
          <Title order={2} size="h3">
            Data Stewardship
          </Title>
          <SemanticPill tone="neutral">
            Read-Only HTTP · CLI Mutations
          </SemanticPill>
        </Group>
        <SegmentedControl
          size="xs"
          aria-label="Stewardship workspace section"
          value={stewardshipTab}
          onChange={(val) =>
            setStewardshipTab(
              val as "overview" | "intra-store" | "attribution" | "decisions",
            )
          }
          data={[
            { label: "Overview & Candidates", value: "overview" },
            { label: "Intra-Store Identity", value: "intra-store" },
            { label: "Attribution Quality", value: "attribution" },
            { label: "Decision History", value: "decisions" },
          ]}
        />
      </Group>

      {stewardshipTab === "intra-store" ? (
        <IntraStoreIdentityPanel
          sourceCode={capabilities.selectedSource?.code ?? null}
          dateFrom={state.dateFrom}
          dateTo={state.dateTo}
          ga4PropertyCode={boundGa4.active?.property_code ?? null}
          adsAccountCode={boundAds.active?.property_code ?? null}
          buildProductDetailHref={(canonicalId) =>
            buildHref(`/products/${canonicalId}`)
          }
          buildProductsSearchHref={(q) =>
            buildHref("/products", { q, page: 1 })
          }
        />
      ) : stewardshipTab === "attribution" ? (
        <AttributionQualityPanel
          sourceCode={capabilities.selectedSource?.code ?? null}
          dateFrom={state.dateFrom}
          dateTo={state.dateTo}
          gscPropertyCode={boundGsc.active?.property_code ?? null}
          ga4PropertyCode={boundGa4.active?.property_code ?? null}
          adsAccountCode={boundAds.active?.property_code ?? null}
          buildProductDetailHref={(canonicalId) =>
            buildHref(`/products/${canonicalId}`)
          }
          buildProductsSearchHref={(q) =>
            buildHref("/products", { q, page: 1 })
          }
        />
      ) : stewardshipTab === "decisions" ? (
        <ReconciliationDecisionsPanel
          sourceCode={capabilities.selectedSource?.code ?? null}
        />
      ) : (
        <>
          {/* Operational KPI Strip */}
          <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }} spacing="sm">
            <Paper
              withBorder
              p="sm"
              style={
                failedSourcesCount > 0
                  ? { borderColor: dangerColors.bd }
                  : undefined
              }
            >
              <Text size="xs" fw={600} c="dimmed">
                Registered Catalog Sources
              </Text>
              <Text size="xl" fw={700} className="pip-tabular" mt={2}>
                {sourcesQuery.isPending
                  ? "…"
                  : (sourcesQuery.data?.length ?? 0)}
              </Text>
              <Text size="xs" c="dimmed" mt={2}>
                {failedSourcesCount > 0
                  ? `${failedSourcesCount} failed latest sync`
                  : "All latest catalog syncs succeeded"}
              </Text>
            </Paper>

            <Paper withBorder p="sm">
              <Text size="xs" fw={600} c="dimmed">
                Recent Ingestion Runs
              </Text>
              <Text size="xl" fw={700} className="pip-tabular" mt={2}>
                {runsQuery.isPending ? "…" : (runsQuery.data?.length ?? 0)}
              </Text>
              <Text size="xs" c="dimmed" mt={2}>
                {issueRuns.length > 0
                  ? `${issueRuns.length} run${issueRuns.length === 1 ? "" : "s"} with failures/rejections`
                  : "0 failed or rejected runs in last 25"}
              </Text>
            </Paper>

            <Paper withBorder p="sm">
              <Text size="xs" fw={600} c="dimmed">
                Pending Match Candidates
              </Text>
              <Text size="xl" fw={700} className="pip-tabular" mt={2}>
                {reconSummaryQuery.isPending
                  ? "…"
                  : formatAnalyticalValue(
                      reconSummaryQuery.data?.pending_candidates ?? 0,
                      "count",
                    )}
              </Text>
              <Text size="xs" c="dimmed" className="pip-tabular" mt={2}>
                {reconSummaryQuery.data
                  ? `${reconSummaryQuery.data.accepted_candidates} accepted · ${reconSummaryQuery.data.rejected_candidates} rejected · ${reconSummaryQuery.data.total_source_products} listings → ${reconSummaryQuery.data.total_canonical_products} canonical`
                  : "Loading reconciliation summary…"}
              </Text>
            </Paper>

            <Paper withBorder p="sm">
              <Text size="xs" fw={600} c="dimmed">
                Operational Boundary
              </Text>
              <Text size="xs" mt={4}>
                Source-level ingestion or identity warnings highlight localized
                exceptions and do not imply every product is affected.
                Refreshing from API re-queries PostgreSQL and never triggers
                external syncs.
              </Text>
            </Paper>
          </SimpleGrid>

          {/* Section 1: Source Ingestion Status & Recent Runs */}
          <SimpleGrid cols={{ base: 1, xl: 2 }} spacing="sm">
            {/* Catalog Source Registry */}
            <Paper withBorder p="sm">
              <Stack gap="xs">
                <Group justify="space-between" align="center">
                  <Title order={3} size="h4">
                    Catalog Source Registry
                  </Title>
                  <Text size="xs" c="dimmed">
                    Registered catalog connectors
                  </Text>
                </Group>
                {sourcesQuery.isError ? (
                  <AnalyticalState
                    kind="error"
                    title={translateApiError(sourcesQuery.error).title}
                    error={translateApiError(sourcesQuery.error)}
                    actionLabel="Retry"
                    onAction={() => void sourcesQuery.refetch()}
                  />
                ) : (
                  <Box
                    style={{ overflowX: "auto" }}
                    tabIndex={0}
                    role="region"
                    aria-label="Registered catalog sources table"
                  >
                    <Table
                      miw={480}
                      striped
                      highlightOnHover
                      verticalSpacing="xs"
                      horizontalSpacing="xs"
                      aria-label="Registered catalog sources"
                    >
                      <Table.Thead>
                        <Table.Tr>
                          <Table.Th>Source</Table.Th>
                          <Table.Th ta="right">Products</Table.Th>
                          <Table.Th>Last Status</Table.Th>
                          <Table.Th>Last Catalog Sync</Table.Th>
                          <Table.Th ta="right">Explore</Table.Th>
                        </Table.Tr>
                      </Table.Thead>
                      <Table.Tbody>
                        {(sourcesQuery.data ?? []).map((src) => (
                          <Table.Tr key={src.code}>
                            <Table.Td>
                              <Stack gap={1}>
                                <Text size="xs" fw={600}>
                                  {src.name}
                                </Text>
                                <Text size="xs" c="dimmed" ff="monospace">
                                  {src.code} · {src.source_type}
                                </Text>
                              </Stack>
                            </Table.Td>
                            <Table.Td ta="right" className="pip-tabular">
                              {formatAnalyticalValue(
                                src.product_count,
                                "count",
                              )}
                            </Table.Td>
                            <Table.Td>
                              <SemanticPill
                                tone={getIngestionTone(src.last_run_status)}
                              >
                                {src.last_run_status ?? "Never run"}
                              </SemanticPill>
                            </Table.Td>
                            <Table.Td className="pip-tabular">
                              <Text size="xs">
                                {formatIngestionTimestamp(src.last_run_at)}
                              </Text>
                            </Table.Td>
                            <Table.Td ta="right">
                              <Anchor
                                component={Link}
                                to={buildHref("/products", {
                                  store: src.code,
                                  scope: "selected_store",
                                  page: 1,
                                })}
                                state={stewardshipReturnState}
                                size="xs"
                                fw={600}
                                style={{ color: linkColor }}
                              >
                                Products
                              </Anchor>
                            </Table.Td>
                          </Table.Tr>
                        ))}
                      </Table.Tbody>
                    </Table>
                  </Box>
                )}
              </Stack>
            </Paper>

            {/* Recent Catalog Ingestion Runs */}
            <Paper withBorder p="sm">
              <Stack gap="xs">
                <Group
                  justify="space-between"
                  align="center"
                  wrap="wrap"
                  gap="xs"
                >
                  <Title order={3} size="h4">
                    Recent Catalog Ingestion Runs
                  </Title>
                  <SegmentedControl
                    size="xs"
                    aria-label="Filter catalog ingestion runs"
                    value={runsFilter}
                    onChange={(v) => setRunsFilter(v as "all" | "issues")}
                    data={[
                      {
                        value: "all",
                        label: `All (${runsQuery.data?.length ?? 0})`,
                      },
                      {
                        value: "issues",
                        label: `Issues (${issueRuns.length})`,
                      },
                    ]}
                  />
                </Group>

                {runsQuery.isError ? (
                  <AnalyticalState
                    kind="error"
                    title={translateApiError(runsQuery.error).title}
                    error={translateApiError(runsQuery.error)}
                    actionLabel="Retry"
                    onAction={() => void runsQuery.refetch()}
                  />
                ) : visibleRuns.length === 0 ? (
                  <Text size="xs" c="dimmed" py="sm">
                    {runsFilter === "issues"
                      ? "No failed, running, or partially rejected catalog ingestion runs found."
                      : "No catalog ingestion runs recorded."}
                  </Text>
                ) : (
                  <Box
                    style={{ overflowX: "auto" }}
                    tabIndex={0}
                    role="region"
                    aria-label="Recent catalog ingestion runs table"
                  >
                    <Table
                      miw={480}
                      striped
                      highlightOnHover
                      verticalSpacing="xs"
                      horizontalSpacing="xs"
                      aria-label="Recent catalog ingestion runs"
                    >
                      <Table.Thead>
                        <Table.Tr>
                          <Table.Th>Run</Table.Th>
                          <Table.Th>Status</Table.Th>
                          <Table.Th ta="right">Created / Upd / Rej</Table.Th>
                          <Table.Th>Finished</Table.Th>
                        </Table.Tr>
                      </Table.Thead>
                      <Table.Tbody>
                        {visibleRuns.slice(0, 8).map((run) => (
                          <Table.Tr key={run.id}>
                            <Table.Td>
                              <Stack gap={1}>
                                <Text size="xs" fw={600} ff="monospace">
                                  #{run.id} · {run.source_code}
                                </Text>
                                <Text size="xs" c="dimmed">
                                  {run.fixture_name}
                                </Text>
                                {run.error_summary && (
                                  <Text size="xs" c="red">
                                    {run.error_summary}
                                  </Text>
                                )}
                              </Stack>
                            </Table.Td>
                            <Table.Td>
                              <SemanticPill tone={getIngestionTone(run.status)}>
                                {run.status}
                              </SemanticPill>
                            </Table.Td>
                            <Table.Td ta="right" className="pip-tabular">
                              <Text size="xs">
                                +{run.records_created} / ~{run.records_updated}{" "}
                                / !{run.records_rejected}
                              </Text>
                            </Table.Td>
                            <Table.Td className="pip-tabular">
                              <Text size="xs">
                                {formatIngestionTimestamp(
                                  run.finished_at ?? run.started_at,
                                )}
                              </Text>
                            </Table.Td>
                          </Table.Tr>
                        ))}
                      </Table.Tbody>
                    </Table>
                  </Box>
                )}
              </Stack>
            </Paper>
          </SimpleGrid>

          {/* Secondary On-Demand Channel Import History for Active Store */}
          {capabilities.channels.hasAnyTelemetry && (
            <Paper withBorder px="sm" py="xs">
              <Group justify="space-between" align="center">
                <Text size="xs" fw={600}>
                  Active Store Channel Import History (
                  {capabilities.selectedSource?.name ?? "Active Store"})
                </Text>
                <Button
                  size="compact-xs"
                  variant="subtle"
                  rightSection={
                    showChannelImports ? (
                      <ChevronUp size={14} />
                    ) : (
                      <ChevronDown size={14} />
                    )
                  }
                  onClick={() => setShowChannelImports((prev) => !prev)}
                >
                  {showChannelImports
                    ? "Hide channel imports"
                    : "Show GSC / GA4 / Ads imports"}
                </Button>
              </Group>
              <Collapse in={showChannelImports}>
                <SimpleGrid cols={{ base: 1, lg: 3 }} spacing="sm" mt="sm">
                  {boundGsc.active && (
                    <Paper withBorder p="xs">
                      <Text size="xs" fw={700} mb={4}>
                        GSC ({boundGsc.active.property_code})
                      </Text>
                      {gscImportsQuery.isPending ? (
                        <Text size="xs" c="dimmed">
                          Loading…
                        </Text>
                      ) : (gscImportsQuery.data?.length ?? 0) === 0 ? (
                        <Text size="xs" c="dimmed">
                          No GSC import runs recorded.
                        </Text>
                      ) : (
                        <Stack gap={4}>
                          {(gscImportsQuery.data ?? [])
                            .slice(0, 4)
                            .map((imp) => (
                              <Group
                                key={imp.id}
                                justify="space-between"
                                gap="xs"
                                wrap="nowrap"
                              >
                                <Text size="xs" className="pip-tabular">
                                  #{imp.id} ({imp.date_start}..{imp.date_end})
                                </Text>
                                <SemanticPill
                                  tone={getIngestionTone(imp.status)}
                                >
                                  {imp.status}
                                </SemanticPill>
                              </Group>
                            ))}
                        </Stack>
                      )}
                    </Paper>
                  )}

                  {boundGa4.active && (
                    <Paper withBorder p="xs">
                      <Text size="xs" fw={700} mb={4}>
                        GA4 ({boundGa4.active.property_code})
                      </Text>
                      {ga4ImportsQuery.isPending ? (
                        <Text size="xs" c="dimmed">
                          Loading…
                        </Text>
                      ) : (ga4ImportsQuery.data?.items.length ?? 0) === 0 ? (
                        <Text size="xs" c="dimmed">
                          No GA4 import runs recorded.
                        </Text>
                      ) : (
                        <Stack gap={4}>
                          {(ga4ImportsQuery.data?.items ?? [])
                            .slice(0, 4)
                            .map((imp) => (
                              <Group
                                key={imp.id}
                                justify="space-between"
                                gap="xs"
                                wrap="nowrap"
                              >
                                <Text size="xs" className="pip-tabular">
                                  #{imp.id} ({imp.date_start}..{imp.date_end})
                                </Text>
                                <SemanticPill
                                  tone={getIngestionTone(imp.status)}
                                >
                                  {imp.status}
                                </SemanticPill>
                              </Group>
                            ))}
                        </Stack>
                      )}
                    </Paper>
                  )}

                  {boundAds.active && (
                    <Paper withBorder p="xs">
                      <Text size="xs" fw={700} mb={4}>
                        Google Ads ({boundAds.active.property_code})
                      </Text>
                      {adsImportsQuery.isPending ? (
                        <Text size="xs" c="dimmed">
                          Loading…
                        </Text>
                      ) : (adsImportsQuery.data?.length ?? 0) === 0 ? (
                        <Text size="xs" c="dimmed">
                          No Ads import runs recorded.
                        </Text>
                      ) : (
                        <Stack gap={4}>
                          {(adsImportsQuery.data ?? [])
                            .slice(0, 4)
                            .map((imp) => (
                              <Group
                                key={imp.id}
                                justify="space-between"
                                gap="xs"
                                wrap="nowrap"
                              >
                                <Text size="xs" className="pip-tabular">
                                  #{imp.id} · {imp.report_type} (
                                  {imp.date_start}..
                                  {imp.date_end})
                                </Text>
                                <SemanticPill
                                  tone={getIngestionTone(imp.status)}
                                >
                                  {imp.status}
                                </SemanticPill>
                              </Group>
                            ))}
                        </Stack>
                      )}
                    </Paper>
                  )}
                </SimpleGrid>
              </Collapse>
            </Paper>
          )}

          {/* Section 2: Paginated Read-Only Reconciliation Candidates */}
          <Paper withBorder p="sm">
            <Stack gap="sm">
              <Group
                justify="space-between"
                align="center"
                wrap="wrap"
                gap="xs"
              >
                <Stack gap={2}>
                  <Title order={3} size="h4">
                    Cross-Store Reconciliation Candidates (Read-Only)
                  </Title>
                  <Text size="xs" c="dimmed">
                    Server-paginated cross-store match triage. Copy an operator
                    CLI command below to accept, reject, or split links safely
                    outside the browser.
                  </Text>
                  <Text size="xs" c="dimmed">
                    Product thumbnails are visual aids only — identical
                    photographs do not establish SKU equivalence across
                    refurbished configurations.
                  </Text>
                </Stack>
                <SemanticPill tone="neutral">
                  {totalCandidates} matching{" "}
                  {totalCandidates === 1 ? "candidate" : "candidates"}
                </SemanticPill>
              </Group>

              {/* Filter Bar */}
              <Group gap="xs" wrap="wrap" align="flex-end">
                <TextInput
                  aria-label="Search reconciliation candidates"
                  placeholder="Search SKU, title, or external ID…"
                  size="xs"
                  w={240}
                  leftSection={<Search size={13} />}
                  value={searchDraft}
                  onChange={(e) => handleSearchChange(e.currentTarget.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      if (debounceRef.current !== null) {
                        window.clearTimeout(debounceRef.current);
                        debounceRef.current = null;
                      }
                      updateUrlState({ q: searchDraft.trim(), page: 1 });
                    }
                  }}
                />

                <Select
                  aria-label="Filter candidate status"
                  size="xs"
                  w={145}
                  clearable
                  placeholder="All statuses"
                  value={state.candStatus}
                  onChange={(val) =>
                    updateUrlState({
                      candStatus: (val as UrlCandidateStatus | null) ?? null,
                      page: 1,
                    })
                  }
                  data={[
                    { value: "pending", label: "Pending" },
                    { value: "accepted", label: "Accepted" },
                    { value: "rejected", label: "Rejected" },
                    { value: "superseded", label: "Superseded" },
                  ]}
                />

                {sourcePairOptions.length > 0 && (
                  <Select
                    aria-label="Filter source pair"
                    size="xs"
                    w={230}
                    clearable
                    placeholder="All source pairs"
                    value={state.sourcePair}
                    onChange={(val) =>
                      updateUrlState({ sourcePair: val ?? null, page: 1 })
                    }
                    data={sourcePairOptions}
                  />
                )}

                <TextInput
                  aria-label="Filter reconciliation rule name"
                  placeholder="Rule (e.g. exact_sku_gtin)"
                  size="xs"
                  w={170}
                  value={ruleDraft}
                  onChange={(e) => setRuleDraft(e.currentTarget.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") applyAdvancedCandidateFilters();
                  }}
                />

                <TextInput
                  aria-label="Minimum confidence score"
                  placeholder="Min conf (0..1)"
                  size="xs"
                  w={115}
                  value={minConfDraft}
                  onChange={(e) => setMinConfDraft(e.currentTarget.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") applyAdvancedCandidateFilters();
                  }}
                />

                <TextInput
                  aria-label="Maximum confidence score"
                  placeholder="Max conf (0..1)"
                  size="xs"
                  w={115}
                  value={maxConfDraft}
                  onChange={(e) => setMaxConfDraft(e.currentTarget.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") applyAdvancedCandidateFilters();
                  }}
                />

                <Button
                  size="xs"
                  variant="default"
                  onClick={applyAdvancedCandidateFilters}
                >
                  Apply
                </Button>

                {hasCandidateFilters && (
                  <Button
                    size="xs"
                    variant="subtle"
                    leftSection={<X size={13} />}
                    onClick={() => {
                      setSearchDraft("");
                      setRuleDraft("");
                      setMinConfDraft("");
                      setMaxConfDraft("");
                      updateUrlState({
                        candStatus: null,
                        sourcePair: null,
                        ruleName: null,
                        minConfidence: null,
                        maxConfidence: null,
                        q: "",
                        page: 1,
                      });
                    }}
                  >
                    Clear filters
                  </Button>
                )}
              </Group>

              {/* Candidates List */}
              {candidatesQuery.isError ? (
                <AnalyticalState
                  kind="error"
                  title={translateApiError(candidatesQuery.error).title}
                  error={translateApiError(candidatesQuery.error)}
                  actionLabel="Retry"
                  onAction={() => void candidatesQuery.refetch()}
                />
              ) : candidatesQuery.isPending ? (
                <AnalyticalState
                  kind="loading"
                  title="Loading reconciliation candidates…"
                  description="Fetching server-paginated match candidates and structured evidence."
                />
              ) : pageItems.length === 0 ? (
                <AnalyticalState
                  kind="empty"
                  title="No reconciliation candidates match the active filters"
                  description="Adjust status, search query, or confidence bounds to inspect other candidates."
                />
              ) : (
                <Stack gap="sm">
                  {pageItems.map((cand) => {
                    const evidenceSummary = summarizeEvidenceEntries(
                      cand.evidence,
                    );
                    const isJsonOpen = Boolean(expandedEvidenceIds[cand.id]);

                    return (
                      <Paper
                        key={cand.id}
                        withBorder
                        p="sm"
                        data-testid={`candidate-card-${cand.id}`}
                      >
                        <Stack gap="xs">
                          {/* Candidate Header */}
                          <Group
                            justify="space-between"
                            align="center"
                            wrap="wrap"
                            gap="xs"
                          >
                            <Group gap="xs" wrap="wrap">
                              <Text size="sm" fw={700} ff="monospace">
                                Candidate #{cand.id}
                              </Text>
                              <SemanticPill
                                tone={getCandidateTone(cand.status)}
                              >
                                {cand.status}
                              </SemanticPill>
                              <SemanticPill tone="accent">
                                {cand.rule_name}
                              </SemanticPill>
                              <SemanticPill tone="neutral">
                                Confidence:{" "}
                                {Number(cand.confidence_score).toFixed(3)}
                              </SemanticPill>
                            </Group>
                            <Text size="xs" c="dimmed" className="pip-tabular">
                              Updated:{" "}
                              {formatIngestionTimestamp(cand.updated_at)}
                            </Text>
                          </Group>

                          {/* Left vs Right Product Comparison */}
                          <SimpleGrid cols={{ base: 1, md: 2 }} spacing="xs">
                            <Paper withBorder p="xs">
                              <Group
                                justify="space-between"
                                align="flex-start"
                                wrap="nowrap"
                                gap="xs"
                              >
                                <Group
                                  gap="xs"
                                  wrap="nowrap"
                                  align="flex-start"
                                  style={{ minWidth: 0 }}
                                >
                                  <ProductThumbnail
                                    src={cand.left_primary_thumbnail_url}
                                    size={52}
                                    decorative
                                    testId={`candidate-left-thumb-${cand.id}`}
                                  />
                                  <Stack gap={2} style={{ minWidth: 0 }}>
                                    <Group gap={6} wrap="wrap">
                                      <SemanticPill tone="neutral">
                                        Left · {cand.left_source_code}
                                      </SemanticPill>
                                      <Text size="xs" c="dimmed" ff="monospace">
                                        ext #{cand.left_external_id} · canon #
                                        {cand.left_canonical_id}
                                      </Text>
                                    </Group>
                                    <Text size="xs" fw={600}>
                                      {decodeHtmlEntities(cand.left_title)}
                                    </Text>
                                    <Text size="xs" c="dimmed" ff="monospace">
                                      SKU: {cand.left_sku ?? "—"}{" "}
                                      (source_product #{cand.left_id})
                                    </Text>
                                  </Stack>
                                </Group>
                                <Anchor
                                  component={Link}
                                  to={buildHref(
                                    `/products/${cand.left_canonical_id}`,
                                    { store: cand.left_source_code },
                                  )}
                                  state={stewardshipReturnState}
                                  size="xs"
                                  fw={600}
                                  style={{ color: linkColor, flexShrink: 0 }}
                                >
                                  Inspect
                                </Anchor>
                              </Group>
                            </Paper>

                            <Paper withBorder p="xs">
                              <Group
                                justify="space-between"
                                align="flex-start"
                                wrap="nowrap"
                                gap="xs"
                              >
                                <Group
                                  gap="xs"
                                  wrap="nowrap"
                                  align="flex-start"
                                  style={{ minWidth: 0 }}
                                >
                                  <ProductThumbnail
                                    src={cand.right_primary_thumbnail_url}
                                    size={52}
                                    decorative
                                    testId={`candidate-right-thumb-${cand.id}`}
                                  />
                                  <Stack gap={2} style={{ minWidth: 0 }}>
                                    <Group gap={6} wrap="wrap">
                                      <SemanticPill tone="neutral">
                                        Right · {cand.right_source_code}
                                      </SemanticPill>
                                      <Text size="xs" c="dimmed" ff="monospace">
                                        ext #{cand.right_external_id} · canon #
                                        {cand.right_canonical_id}
                                      </Text>
                                    </Group>
                                    <Text size="xs" fw={600}>
                                      {decodeHtmlEntities(cand.right_title)}
                                    </Text>
                                    <Text size="xs" c="dimmed" ff="monospace">
                                      SKU: {cand.right_sku ?? "—"}{" "}
                                      (source_product #{cand.right_id})
                                    </Text>
                                  </Stack>
                                </Group>
                                <Anchor
                                  component={Link}
                                  to={buildHref(
                                    `/products/${cand.right_canonical_id}`,
                                    { store: cand.right_source_code },
                                  )}
                                  state={stewardshipReturnState}
                                  size="xs"
                                  fw={600}
                                  style={{ color: linkColor, flexShrink: 0 }}
                                >
                                  Inspect
                                </Anchor>
                              </Group>
                            </Paper>
                          </SimpleGrid>

                          {/* Structured Evidence + Raw JSON Toggle */}
                          <Group
                            justify="space-between"
                            align="center"
                            wrap="wrap"
                            gap="xs"
                          >
                            <Group gap={6} wrap="wrap">
                              <Text size="xs" fw={600} c="dimmed">
                                Evidence:
                              </Text>
                              {evidenceSummary.length > 0 ? (
                                evidenceSummary.map((entry) => (
                                  <SemanticPill
                                    key={`${cand.id}-${entry.key}`}
                                    tone={entry.isFixture ? "warn" : "neutral"}
                                  >
                                    {entry.isFixture
                                      ? entry.value
                                      : `${entry.key}: ${entry.value}`}
                                  </SemanticPill>
                                ))
                              ) : (
                                <Text size="xs" c="dimmed">
                                  No summary fields
                                </Text>
                              )}
                            </Group>
                            <Button
                              size="compact-xs"
                              variant="subtle"
                              rightSection={
                                isJsonOpen ? (
                                  <ChevronUp size={13} />
                                ) : (
                                  <ChevronDown size={13} />
                                )
                              }
                              onClick={() => toggleEvidence(cand.id)}
                            >
                              {isJsonOpen
                                ? "Hide raw evidence JSON"
                                : "Show raw evidence JSON"}
                            </Button>
                          </Group>

                          <Collapse in={isJsonOpen}>
                            <Code block>
                              {JSON.stringify(cand.evidence, null, 2)}
                            </Code>
                          </Collapse>

                          {/* Non-Executing Operator CLI Helper */}
                          <CandidateCliHelper candidate={cand} />
                        </Stack>
                      </Paper>
                    );
                  })}
                </Stack>
              )}

              {/* Server Pagination Footer */}
              <Group
                justify="space-between"
                align="center"
                wrap="wrap"
                gap="xs"
              >
                <Text size="xs" c="dimmed" className="pip-tabular">
                  Showing {rangeStart}–{rangeEnd} of {totalCandidates}{" "}
                  candidates (Page {state.page} of {totalPages})
                </Text>
                <Group gap="xs">
                  <Select
                    aria-label="Candidates per page"
                    size="xs"
                    w={105}
                    value={String(pageSize)}
                    onChange={(val) =>
                      updateUrlState({
                        pageSize: Number(val) || 25,
                        page: 1,
                      })
                    }
                    data={[
                      { value: "10", label: "10 / page" },
                      { value: "25", label: "25 / page" },
                      { value: "50", label: "50 / page" },
                    ]}
                  />
                  <Button
                    size="xs"
                    variant="default"
                    disabled={state.page <= 1}
                    onClick={() =>
                      updateUrlState({ page: Math.max(1, state.page - 1) })
                    }
                  >
                    Previous
                  </Button>
                  <Button
                    size="xs"
                    variant="default"
                    disabled={!candidatesQuery.data?.has_more}
                    onClick={() => updateUrlState({ page: state.page + 1 })}
                  >
                    Next
                  </Button>
                </Group>
              </Group>
            </Stack>
          </Paper>
        </>
      )}
    </Stack>
  );
}
