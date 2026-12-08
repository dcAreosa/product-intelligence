import {
  Alert,
  Button,
  Collapse,
  Group,
  Paper,
  Stack,
  Text,
  useComputedColorScheme,
} from "@mantine/core";
import { ChevronDown, ChevronUp, ShieldAlert } from "lucide-react";
import { useState } from "react";
import type {
  AnalyticalQuality,
  WindowCoverageReport,
} from "../../api/intelligence";
import { deriveCoverageStatus } from "../../domain/analyticalFormat";
import type { StoreCapabilities } from "../../domain/capabilities";
import { getSemanticToneColors } from "../../theme/pipTheme";
import { CoverageIndicator } from "../analytical/CoverageIndicator";
import { SemanticPill } from "../analytical/SemanticPill";

export interface CompareCoverageAndQualityStripProps {
  windowCoverage?: WindowCoverageReport | null;
  secondaryWindowCoverage?: WindowCoverageReport | null;
  quality?: AnalyticalQuality | null;
  secondaryQuality?: AnalyticalQuality | null;
  capabilities: StoreCapabilities;
  /** Limitations directly affecting metrics currently displayed in this comparison. */
  directWarnings?: string[];
  /** Secondary store-wide or source-quality diagnostics disclosed on demand. */
  secondaryDiagnostics?: string[];
  onOpenProvenance: () => void;
}

export function CompareCoverageAndQualityStrip({
  windowCoverage,
  secondaryWindowCoverage,
  quality,
  secondaryQuality,
  capabilities,
  directWarnings = [],
  secondaryDiagnostics = [],
  onOpenProvenance,
}: CompareCoverageAndQualityStripProps) {
  const [showDiagnostics, setShowDiagnostics] = useState(false);
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";
  const warnColors = getSemanticToneColors("warn", dark);

  const mergedDirect: string[] = [];
  const pushUnique = (target: string[], msg: string) => {
    const trimmed = msg.trim();
    if (trimmed && !target.includes(trimmed)) {
      target.push(trimmed);
    }
  };

  if (quality && quality.currency_compatible === false) {
    pushUnique(
      mergedDirect,
      `GA4 currency mismatch: catalog is ${quality.catalog_currency} while GA4 property is ${quality.ga4_currency ?? "unknown"}. GA4 Item Revenue is withheld.`,
    );
  }
  if (quality && quality.ads_currency_compatible === false) {
    pushUnique(
      mergedDirect,
      `Google Ads currency mismatch: catalog is ${quality.catalog_currency} while Ads account is ${quality.ads_currency ?? "unknown"}. Paid Shopping monetary metrics are withheld.`,
    );
  }
  if (secondaryQuality && secondaryQuality.currency_compatible === false) {
    pushUnique(
      mergedDirect,
      `Previous-period GA4 currency mismatch: catalog is ${secondaryQuality.catalog_currency} while prior GA4 property is ${secondaryQuality.ga4_currency ?? "unknown"}. Prior GA4 Item Revenue is withheld.`,
    );
  }
  if (secondaryQuality && secondaryQuality.ads_currency_compatible === false) {
    pushUnique(
      mergedDirect,
      `Previous-period Google Ads currency mismatch: catalog is ${secondaryQuality.catalog_currency} while prior Ads account is ${secondaryQuality.ads_currency ?? "unknown"}. Prior Paid Shopping monetary metrics are withheld.`,
    );
  }
  for (const w of directWarnings) {
    pushUnique(mergedDirect, w);
  }

  const mergedSecondary: string[] = [];
  for (const d of secondaryDiagnostics) {
    if (!mergedDirect.includes(d.trim())) {
      pushUnique(mergedSecondary, d);
    }
  }

  if (
    !windowCoverage &&
    mergedDirect.length === 0 &&
    mergedSecondary.length === 0
  ) {
    return null;
  }

  return (
    <Stack gap={6}>
      {windowCoverage && (
        <Paper withBorder px="sm" py={6}>
          <Stack gap={6}>
            <Group justify="space-between" align="center" wrap="wrap" gap="xs">
              <Group gap="xs" wrap="wrap" align="center">
                <Text size="xs" fw={600} c="dimmed">
                  Coverage:
                </Text>
                {capabilities.channels.hasGsc && (
                  <CoverageIndicator
                    sourceLabel="GSC"
                    scope="store_property"
                    status={deriveCoverageStatus(windowCoverage.gsc)}
                    coveredDays={windowCoverage.gsc.covered_days}
                    requestedDays={windowCoverage.gsc.requested_days}
                    coveredFrom={windowCoverage.gsc.covered_from}
                    coveredTo={windowCoverage.gsc.covered_to}
                    timeZone={windowCoverage.gsc.time_zone}
                    warning={windowCoverage.gsc.warning}
                  />
                )}
                {capabilities.channels.hasGa4 && (
                  <CoverageIndicator
                    sourceLabel="GA4"
                    scope="store_property"
                    status={deriveCoverageStatus(windowCoverage.ga4)}
                    coveredDays={windowCoverage.ga4.covered_days}
                    requestedDays={windowCoverage.ga4.requested_days}
                    coveredFrom={windowCoverage.ga4.covered_from}
                    coveredTo={windowCoverage.ga4.covered_to}
                    timeZone={windowCoverage.ga4.time_zone}
                    warning={windowCoverage.ga4.warning}
                  />
                )}
                {capabilities.channels.hasAds && windowCoverage.ads && (
                  <CoverageIndicator
                    sourceLabel="Ads"
                    scope="store_property"
                    status={deriveCoverageStatus(windowCoverage.ads)}
                    coveredDays={windowCoverage.ads.covered_days}
                    requestedDays={windowCoverage.ads.requested_days}
                    coveredFrom={windowCoverage.ads.covered_from}
                    coveredTo={windowCoverage.ads.covered_to}
                    timeZone={windowCoverage.ads.time_zone}
                    warning={windowCoverage.ads.warning}
                  />
                )}
                {secondaryWindowCoverage &&
                  (() => {
                    const priorParts: string[] = [];
                    if (capabilities.channels.hasGsc) {
                      priorParts.push(
                        `GSC ${secondaryWindowCoverage.gsc.covered_days}/${secondaryWindowCoverage.gsc.requested_days}d`,
                      );
                    }
                    if (capabilities.channels.hasGa4) {
                      priorParts.push(
                        `GA4 ${secondaryWindowCoverage.ga4.covered_days}/${secondaryWindowCoverage.ga4.requested_days}d`,
                      );
                    }
                    if (
                      capabilities.channels.hasAds &&
                      secondaryWindowCoverage.ads
                    ) {
                      priorParts.push(
                        `Ads ${secondaryWindowCoverage.ads.covered_days}/${secondaryWindowCoverage.ads.requested_days}d`,
                      );
                    }
                    if (priorParts.length === 0) return null;
                    return (
                      <SemanticPill tone="neutral">
                        Prior {priorParts.join(" · ")}
                      </SemanticPill>
                    );
                  })()}
              </Group>

              <Group gap={6} wrap="nowrap">
                {mergedSecondary.length > 0 && (
                  <Button
                    size="compact-xs"
                    variant="subtle"
                    aria-expanded={showDiagnostics}
                    rightSection={
                      showDiagnostics ? (
                        <ChevronUp size={12} />
                      ) : (
                        <ChevronDown size={12} />
                      )
                    }
                    onClick={() => setShowDiagnostics((v) => !v)}
                  >
                    Store diagnostics ({mergedSecondary.length})
                  </Button>
                )}
              </Group>
            </Group>

            {mergedSecondary.length > 0 && (
              <Collapse in={showDiagnostics}>
                <Stack
                  gap={2}
                  pt={6}
                  style={{
                    borderTop: "1px solid var(--mantine-color-default-border)",
                  }}
                >
                  <Group justify="space-between" align="center" wrap="wrap">
                    <Text size="xs" fw={600} c="dimmed">
                      Store-wide &amp; source-quality diagnostics (may not
                      affect every displayed product):
                    </Text>
                    <Button
                      size="compact-xs"
                      variant="subtle"
                      onClick={onOpenProvenance}
                    >
                      Open full provenance
                    </Button>
                  </Group>
                  {mergedSecondary.map((item) => (
                    <Text key={item} size="xs" c="dimmed">
                      • {item}
                    </Text>
                  ))}
                </Stack>
              </Collapse>
            )}
          </Stack>
        </Paper>
      )}

      {mergedDirect.length > 0 && (
        <Alert
          role="status"
          py="xs"
          px="sm"
          icon={<ShieldAlert size={15} />}
          title="Limitations affecting displayed metrics"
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
            {mergedDirect.slice(0, 3).map((item) => (
              <Text key={item} size="xs" style={{ color: warnColors.fg }}>
                • {item}
              </Text>
            ))}
            {mergedDirect.length > 3 && (
              <Button
                size="compact-xs"
                variant="subtle"
                px={0}
                w="fit-content"
                style={{ color: warnColors.fg }}
                onClick={onOpenProvenance}
              >
                +{mergedDirect.length - 3} more in Provenance &amp; Coverage
              </Button>
            )}
          </Stack>
        </Alert>
      )}
    </Stack>
  );
}
