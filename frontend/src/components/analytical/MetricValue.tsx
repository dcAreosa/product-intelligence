import { Box, Text, Tooltip, useComputedColorScheme } from "@mantine/core";
import {
  type AnalyticalMetricStatus,
  METRIC_STATUS_META,
  type MetricFormatUnit,
  formatAnalyticalValue,
} from "../../domain/analyticalFormat";
import { SemanticPill } from "./SemanticPill";

export interface MetricProvenancePayload {
  status: AnalyticalMetricStatus;
  title: string;
  reason: string;
}

export interface MetricValueProps {
  value: number | string | null | undefined;
  status: AnalyticalMetricStatus;
  unit: MetricFormatUnit;
  currency?: string;
  metricLabel?: string;
  reason?: string | null;
  subCentPrecision?: boolean;
  onInspectProvenance?: (payload: MetricProvenancePayload) => void;
}

export function MetricValue({
  value,
  status,
  unit,
  currency = "EUR",
  metricLabel,
  reason,
  subCentPrecision = false,
  onInspectProvenance,
}: MetricValueProps) {
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";
  const mutedColor = dark ? "#cbd5e1" : "#475569";

  // Guard: never silently coerce null/undefined into 0 even if status was mis-specified
  const effectiveStatus: AnalyticalMetricStatus =
    (status === "observed" || status === "observed_zero") &&
    (value === null || value === undefined || value === "")
      ? "not_observed"
      : status;

  const meta = METRIC_STATUS_META[effectiveStatus];
  const explanation = reason?.trim() || meta.aria;
  const formatted = formatAnalyticalValue(
    value,
    unit,
    currency,
    subCentPrecision,
  );
  const provenancePayload: MetricProvenancePayload = {
    status: effectiveStatus,
    title: metricLabel
      ? `${metricLabel}: ${meta.short}`
      : `Metric status: ${meta.short}`,
    reason: explanation,
  };

  let rendered: React.ReactNode;

  if (effectiveStatus === "observed") {
    rendered = (
      <Text
        span
        size="xs"
        fw={600}
        className="pip-tabular"
        style={{ whiteSpace: "nowrap" }}
      >
        {formatted}
      </Text>
    );
  } else if (effectiveStatus === "observed_zero") {
    // Phase 8B.0 amendment (§8): render clean numeric 0 (never "(0 obs)") with accessible explanation
    rendered = (
      <Text
        span
        size="xs"
        className="pip-tabular"
        style={{ color: mutedColor, whiteSpace: "nowrap" }}
        aria-label={`${formatted} — ${meta.aria}`}
      >
        {formatted}
      </Text>
    );
  } else if (effectiveStatus === "not_observed") {
    rendered = (
      <Text span size="xs" style={{ color: mutedColor }} aria-label={meta.aria}>
        —
      </Text>
    );
  } else {
    const tone = effectiveStatus === "incompatible" ? "neutral" : "warn";
    const pill = (
      <SemanticPill tone={tone} ariaLabel={`${meta.short}: ${explanation}`}>
        {meta.symbol} {meta.short}
      </SemanticPill>
    );

    rendered = onInspectProvenance ? (
      <Box
        component="button"
        type="button"
        onClick={() => onInspectProvenance(provenancePayload)}
        aria-label={`Inspect why ${metricLabel ?? "metric"} is ${meta.short}`}
        style={{
          background: "none",
          border: 0,
          padding: 0,
          cursor: "pointer",
          display: "inline-flex",
          alignItems: "center",
        }}
      >
        {pill}
      </Box>
    ) : (
      pill
    );
  }

  return (
    <Tooltip label={`${meta.short}: ${explanation}`} multiline w={260}>
      <span
        style={{
          display: "inline-flex",
          alignItems: "center",
          cursor:
            effectiveStatus === "observed"
              ? "default"
              : onInspectProvenance &&
                  effectiveStatus !== "observed_zero" &&
                  effectiveStatus !== "not_observed"
                ? "pointer"
                : "help",
        }}
      >
        {rendered}
      </span>
    </Tooltip>
  );
}
