import { Group, Text, Tooltip } from "@mantine/core";
import type { AnalyticalCoverageStatus } from "../../domain/analyticalFormat";
import type { SemanticTone } from "../../theme/pipTheme";
import { SemanticPill } from "./SemanticPill";

export type CoverageEvidenceScope = "store_property" | "product";

export interface CoverageIndicatorProps {
  sourceLabel: string;
  status: AnalyticalCoverageStatus;
  scope: CoverageEvidenceScope;
  coveredDays?: number | null;
  requestedDays?: number | null;
  coveredFrom?: string | null;
  coveredTo?: string | null;
  timeZone?: string | null;
  warning?: string | null;
}

const COVERAGE_META: Record<
  AnalyticalCoverageStatus,
  { label: string; tone: SemanticTone }
> = {
  complete: { label: "Complete", tone: "ok" },
  partial: { label: "Partial coverage", tone: "warn" },
  outside_coverage: { label: "Outside coverage", tone: "danger" },
};

/**
 * Displays reporting-window coverage while explicitly declaring whether the measurement
 * applies to store/property ingestion coverage or product-level observations.
 */
export function CoverageIndicator({
  sourceLabel,
  status,
  scope,
  coveredDays,
  requestedDays,
  coveredFrom,
  coveredTo,
  timeZone,
  warning,
}: CoverageIndicatorProps) {
  const meta = COVERAGE_META[status];
  const scopeLabel =
    scope === "store_property"
      ? "Store/property coverage"
      : "Product observation coverage";
  const daysText =
    typeof coveredDays === "number" && typeof requestedDays === "number"
      ? `${coveredDays}/${requestedDays}d`
      : null;
  const rangeText =
    coveredFrom && coveredTo ? `${coveredFrom} → ${coveredTo}` : null;

  const tooltipLines = [
    `${sourceLabel} (${scopeLabel})`,
    rangeText ? `Covered dates: ${rangeText}` : null,
    timeZone ? `Source timezone: ${timeZone}` : null,
    warning ?? null,
  ].filter(Boolean);

  return (
    <Tooltip label={tooltipLines.join(" · ")} multiline w={280}>
      <Group gap={6} wrap="nowrap" style={{ display: "inline-flex" }}>
        <SemanticPill
          tone={meta.tone}
          ariaLabel={`${sourceLabel} ${meta.label} (${scopeLabel})`}
        >
          {sourceLabel}
          {daysText ? ` ${daysText}` : ""} · {meta.label}
        </SemanticPill>
        {timeZone && (
          <Text span size="xs" c="dimmed" className="pip-tabular">
            {timeZone}
          </Text>
        )}
      </Group>
    </Tooltip>
  );
}
