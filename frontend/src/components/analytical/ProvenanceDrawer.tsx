import {
  Alert,
  Button,
  Divider,
  Drawer,
  Group,
  Paper,
  Stack,
  Text,
  useComputedColorScheme,
} from "@mantine/core";
import { Link } from "react-router";
import type {
  AnalyticalQuality,
  SourceAvailability,
  WindowCoverageReport,
} from "../../api/intelligence";
import {
  deriveCoverageStatus,
  formatAvailabilityStateLabel,
  formatIngestionTimestamp,
} from "../../domain/analyticalFormat";
import type { StoreCapabilities } from "../../domain/capabilities";
import type { ProcessedWindowCoverageEvaluation } from "../../domain/reportingWindow";
import { getSemanticToneColors } from "../../theme/pipTheme";
import { CoverageIndicator } from "./CoverageIndicator";
import type { MetricProvenancePayload } from "./MetricValue";
import { SemanticPill } from "./SemanticPill";

export interface ChannelAvailabilityEntry {
  label: string;
  availability: SourceAvailability;
}

export interface FreshnessSummary {
  cacheState: "fresh" | "stale" | "fetching" | "unavailable";
  lastApiFetchAt: number | null;
  lastSourceIngestionAt: string | null;
  requestedDateFrom: string;
  requestedDateTo: string;
  windowCoverage?: WindowCoverageReport | null;
  processedCoverage?: ProcessedWindowCoverageEvaluation | null;
  scopeLabel?: string;
  quality?: AnalyticalQuality | null;
  channelAvailabilities?: ChannelAvailabilityEntry[];
}

export interface ProvenanceDrawerProps {
  opened: boolean;
  onClose: () => void;
  focusedMetric?: MetricProvenancePayload | null;
  capabilities: StoreCapabilities;
  freshness: FreshnessSummary;
  stewardshipHref?: string;
  stewardshipReturnTo?: string;
}

function formatClockTimestamp(ms: number | null): string {
  if (!ms) return "Not fetched yet";
  return new Date(ms).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function ProvenanceDrawer({
  opened,
  onClose,
  focusedMetric,
  capabilities,
  freshness,
  stewardshipHref,
  stewardshipReturnTo,
}: ProvenanceDrawerProps) {
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";
  const warnColors = getSemanticToneColors("warn", dark);

  const cacheTone =
    freshness.cacheState === "fresh"
      ? "ok"
      : freshness.cacheState === "fetching"
        ? "accent"
        : freshness.cacheState === "stale"
          ? "warn"
          : "neutral";

  const cacheLabel =
    freshness.cacheState === "fresh"
      ? "Fresh in browser cache"
      : freshness.cacheState === "fetching"
        ? "Refreshing from API"
        : freshness.cacheState === "stale"
          ? "Stale (will revalidate)"
          : "No cached response";

  return (
    <Drawer
      opened={opened}
      onClose={onClose}
      position="right"
      size="md"
      title={focusedMetric?.title ?? "Analytical Provenance & Freshness"}
      closeButtonProps={{ "aria-label": "Close provenance drawer" }}
    >
      <Stack gap="md">
        {focusedMetric && (
          <Alert
            variant="light"
            title={`Status: ${focusedMetric.status}`}
            styles={{
              root: {
                backgroundColor: warnColors.bg,
                border: `1px solid ${warnColors.bd}`,
              },
              title: { color: warnColors.fg },
              message: { color: warnColors.fg },
            }}
          >
            <Text size="xs" style={{ color: warnColors.fg }}>
              {focusedMetric.reason}
            </Text>
          </Alert>
        )}

        <Stack gap="xs">
          <Group justify="space-between" gap="xs">
            <Text size="xs" fw={700} tt="uppercase" c="dimmed">
              Four-Way Data Freshness
            </Text>
            {freshness.scopeLabel && (
              <SemanticPill tone="neutral">{freshness.scopeLabel}</SemanticPill>
            )}
          </Group>

          <Paper withBorder p="xs">
            <Stack gap={6}>
              <Group justify="space-between" gap="xs">
                <Text size="xs" fw={600}>
                  1. Browser cache state
                </Text>
                <SemanticPill tone={cacheTone}>{cacheLabel}</SemanticPill>
              </Group>
              <Group justify="space-between" gap="xs">
                <Text size="xs" fw={600}>
                  2. Last API fetch
                </Text>
                <Text size="xs" className="pip-tabular" c="dimmed">
                  {formatClockTimestamp(freshness.lastApiFetchAt)}
                </Text>
              </Group>
              <Group justify="space-between" gap="xs">
                <Text size="xs" fw={600}>
                  3. Last catalog ingestion
                </Text>
                <Text size="xs" className="pip-tabular" c="dimmed">
                  {formatIngestionTimestamp(freshness.lastSourceIngestionAt)}
                </Text>
              </Group>
              <Group justify="space-between" gap="xs">
                <Text size="xs" fw={600}>
                  4. Reporting window
                </Text>
                <Text size="xs" className="pip-tabular" c="dimmed">
                  {freshness.requestedDateFrom} → {freshness.requestedDateTo}
                </Text>
              </Group>
            </Stack>
          </Paper>
          <Text size="xs" c="dimmed">
            Using &ldquo;Refresh from API&rdquo; re-queries stored PostgreSQL
            records in PIP and does not trigger external WooCommerce, GSC, GA4,
            or Google Ads imports.
          </Text>
        </Stack>

        {freshness.processedCoverage &&
          freshness.processedCoverage.perSource.length > 0 && (
            <Stack gap="xs">
              <Group justify="space-between" gap="xs">
                <Text size="xs" fw={700} tt="uppercase" c="dimmed">
                  Processed Ingestion Coverage
                </Text>
                {freshness.processedCoverage.badgeLabel && (
                  <SemanticPill tone="warn">
                    {freshness.processedCoverage.badgeLabel}
                  </SemanticPill>
                )}
              </Group>
              <Paper withBorder p="xs">
                <Stack gap="xs">
                  {freshness.processedCoverage.perSource.map((source) => (
                    <Stack
                      key={`${source.channel}-${source.propertyCode}`}
                      gap={2}
                    >
                      <Group justify="space-between" gap="xs">
                        <Text size="xs" fw={600}>
                          {source.label} ({source.propertyCode})
                        </Text>
                        <Group gap={4} wrap="nowrap">
                          <SemanticPill
                            tone={
                              !source.hasAnyCoverage ||
                              source.isPartiallyCovered
                                ? "warn"
                                : "ok"
                            }
                          >
                            {source.hasAnyCoverage
                              ? `${source.coveredDays}/${source.requestedDays}d covered`
                              : "No succeeded import"}
                          </SemanticPill>
                          {source.isStale && (
                            <SemanticPill tone="warn">Stale</SemanticPill>
                          )}
                        </Group>
                      </Group>
                      <Text size="xs" c="dimmed" className="pip-tabular">
                        Processed range:{" "}
                        {source.coverageStartDate && source.coverageEndDate
                          ? `${source.coverageStartDate} → ${source.coverageEndDate}`
                          : "None"}{" "}
                        · Latest observed fact:{" "}
                        {source.maxObservedFactDate ?? "None"}
                        {source.lastSucceededImportAt
                          ? ` · Synced: ${formatIngestionTimestamp(source.lastSucceededImportAt)}`
                          : ""}
                      </Text>
                    </Stack>
                  ))}
                </Stack>
              </Paper>
              <Text size="xs" c="dimmed">
                Processed ingestion ranges reflect succeeded import runs in PIP
                and do not guarantee source completeness or finality. Uncovered
                dates are not zero.
              </Text>
            </Stack>
          )}

        {freshness.channelAvailabilities &&
          freshness.channelAvailabilities.length > 0 && (
            <Stack gap="xs">
              <Text size="xs" fw={700} tt="uppercase" c="dimmed">
                Channel Data Availability
              </Text>
              <Paper withBorder p="xs">
                <Stack gap="xs">
                  {freshness.channelAvailabilities.map((entry) => {
                    const stateMeta = formatAvailabilityStateLabel(
                      entry.availability.state,
                    );
                    return (
                      <Stack key={entry.label} gap={2}>
                        <Group justify="space-between" gap="xs">
                          <Text size="xs" fw={600}>
                            {entry.label}
                          </Text>
                          <SemanticPill tone={stateMeta.tone}>
                            {stateMeta.label}
                          </SemanticPill>
                        </Group>
                        <Text size="xs" c="dimmed" className="pip-tabular">
                          Latest date:{" "}
                          {entry.availability.latest_data_date ?? "None"} ·
                          Synced:{" "}
                          {formatIngestionTimestamp(
                            entry.availability.last_import_at,
                          )}
                        </Text>
                        {entry.availability.note && (
                          <Text size="xs" c="dimmed">
                            {entry.availability.note}
                          </Text>
                        )}
                      </Stack>
                    );
                  })}
                </Stack>
              </Paper>
            </Stack>
          )}

        {freshness.quality && (
          <Stack gap="xs">
            <Text size="xs" fw={700} tt="uppercase" c="dimmed">
              Analytical Quality &amp; Caveats
            </Text>
            <Paper withBorder p="xs">
              <Stack gap={6}>
                {freshness.quality.freshness.freshness_note && (
                  <Text size="xs" c="dimmed">
                    {freshness.quality.freshness.freshness_note}
                  </Text>
                )}
                {freshness.quality.warnings.length > 0 && (
                  <Stack gap={2}>
                    <Text size="xs" fw={600}>
                      Warnings
                    </Text>
                    {freshness.quality.warnings.map((w) => (
                      <Text key={w} size="xs" c="dimmed">
                        • {w}
                      </Text>
                    ))}
                  </Stack>
                )}
                {freshness.quality.ambiguous_identity_notes.length > 0 && (
                  <Stack gap={2}>
                    <Text size="xs" fw={600}>
                      Identity Ambiguity Notes
                    </Text>
                    {freshness.quality.ambiguous_identity_notes.map((n) => (
                      <Text key={n} size="xs" c="dimmed">
                        • {n}
                      </Text>
                    ))}
                  </Stack>
                )}
                {freshness.quality.grain_limitations.length > 0 && (
                  <Stack gap={2}>
                    <Text size="xs" fw={600}>
                      Grain Limitations
                    </Text>
                    {freshness.quality.grain_limitations.map((g) => (
                      <Text key={g} size="xs" c="dimmed">
                        • {g}
                      </Text>
                    ))}
                  </Stack>
                )}
              </Stack>
            </Paper>
          </Stack>
        )}

        {freshness.windowCoverage && (
          <Stack gap="xs">
            <Text size="xs" fw={700} tt="uppercase" c="dimmed">
              Store/Property Window Coverage
            </Text>
            <Paper withBorder p="xs">
              <Stack gap="xs">
                <CoverageIndicator
                  sourceLabel="GSC"
                  scope="store_property"
                  status={deriveCoverageStatus(freshness.windowCoverage.gsc)}
                  coveredDays={freshness.windowCoverage.gsc.covered_days}
                  requestedDays={freshness.windowCoverage.gsc.requested_days}
                  coveredFrom={freshness.windowCoverage.gsc.covered_from}
                  coveredTo={freshness.windowCoverage.gsc.covered_to}
                  timeZone={freshness.windowCoverage.gsc.time_zone}
                  warning={freshness.windowCoverage.gsc.warning}
                />
                <CoverageIndicator
                  sourceLabel="GA4"
                  scope="store_property"
                  status={deriveCoverageStatus(freshness.windowCoverage.ga4)}
                  coveredDays={freshness.windowCoverage.ga4.covered_days}
                  requestedDays={freshness.windowCoverage.ga4.requested_days}
                  coveredFrom={freshness.windowCoverage.ga4.covered_from}
                  coveredTo={freshness.windowCoverage.ga4.covered_to}
                  timeZone={freshness.windowCoverage.ga4.time_zone}
                  warning={freshness.windowCoverage.ga4.warning}
                />
                {freshness.windowCoverage.ads && (
                  <CoverageIndicator
                    sourceLabel="Google Ads"
                    scope="store_property"
                    status={deriveCoverageStatus(freshness.windowCoverage.ads)}
                    coveredDays={freshness.windowCoverage.ads.covered_days}
                    requestedDays={freshness.windowCoverage.ads.requested_days}
                    coveredFrom={freshness.windowCoverage.ads.covered_from}
                    coveredTo={freshness.windowCoverage.ads.covered_to}
                    timeZone={freshness.windowCoverage.ads.time_zone}
                    warning={freshness.windowCoverage.ads.warning}
                  />
                )}
              </Stack>
            </Paper>
          </Stack>
        )}

        <Divider />

        <Stack gap="xs">
          <Text size="xs" fw={700} tt="uppercase" c="dimmed">
            Active Store Capabilities
          </Text>
          {capabilities.selectedSource ? (
            <Paper withBorder p="xs">
              <Stack gap={4}>
                <Group justify="space-between">
                  <Text size="xs" fw={600}>
                    {capabilities.selectedSource.name}
                  </Text>
                  <SemanticPill
                    tone={
                      capabilities.mode === "multi_channel"
                        ? "accent"
                        : "neutral"
                    }
                  >
                    {capabilities.mode === "multi_channel"
                      ? "Multi-Channel"
                      : "Commercial Catalog Mode"}
                  </SemanticPill>
                </Group>
                <Text size="xs" ff="monospace" c="dimmed">
                  source_code: {capabilities.selectedSource.code}
                </Text>
                <Text size="xs" c="dimmed">
                  GSC:{" "}
                  {capabilities.channels.defaultGsc?.display_name ??
                    "None configured"}
                  <br />
                  GA4:{" "}
                  {capabilities.channels.defaultGa4?.display_name ??
                    "None configured"}
                  <br />
                  Ads:{" "}
                  {capabilities.channels.defaultAds?.display_name ??
                    "None configured"}
                </Text>
              </Stack>
            </Paper>
          ) : (
            <Text size="xs" c="dimmed">
              Store capability metadata is currently{" "}
              <strong>{capabilities.status}</strong>.
            </Text>
          )}
        </Stack>

        <Divider />

        <Stack gap={4}>
          <Text size="xs" fw={700} tt="uppercase" c="dimmed">
            Analytical Grain &amp; Revenue Boundaries
          </Text>
          <Text size="xs" c="dimmed">
            • WooCommerce price and stock represent point-in-time catalog
            snapshots, never summed across dates.
            <br />• Missing observations render as &ldquo;—&rdquo; and are never
            coerced to verified zero (&ldquo;0&rdquo;).
            <br />• GA4 item revenue and Google Ads attributed conversion value
            are channel observations, distinct from authoritative WooCommerce
            order revenue (not yet ingested).
            <br />• Stores, currencies, GA4 properties, and Ads accounts are
            never mixed.
          </Text>
        </Stack>

        {stewardshipHref && (
          <>
            <Divider />
            <Group justify="flex-end">
              <Button
                component={Link}
                to={stewardshipHref}
                state={
                  stewardshipReturnTo
                    ? {
                        returnTo: stewardshipReturnTo,
                        returnLabel: freshness.scopeLabel ?? "Previous View",
                      }
                    : undefined
                }
                size="xs"
                variant="light"
                onClick={onClose}
              >
                Open Data Stewardship →
              </Button>
            </Group>
          </>
        )}
      </Stack>
    </Drawer>
  );
}
