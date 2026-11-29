import {
  Box,
  Button,
  Group,
  Paper,
  Stack,
  Text,
  Tooltip,
  useComputedColorScheme,
} from "@mantine/core";
import type { SemanticTone } from "../../theme/pipTheme";

export interface CompositionSegment {
  key: string;
  label: string;
  value: number;
  formattedValue: string;
  sharePercent: number | null;
  tone: SemanticTone;
  filterActionLabel?: string;
  onSelectFilter?: () => void;
  active?: boolean;
}

export interface AttributionCompositionBarProps {
  title: string;
  subtitle?: string;
  segments: CompositionSegment[];
  ariaLabel: string;
}

const SEGMENT_BAR_COLORS: Record<
  SemanticTone,
  { light: string; dark: string }
> = {
  ok: { light: "#15803d", dark: "#22c55e" },
  accent: { light: "#364fc7", dark: "#60a5fa" },
  warn: { light: "#d97706", dark: "#f59e0b" },
  danger: { light: "#dc2626", dark: "#f87171" },
  neutral: { light: "#64748b", dark: "#94a3b8" },
};

export function AttributionCompositionBar({
  title,
  subtitle,
  segments,
  ariaLabel,
}: AttributionCompositionBarProps) {
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";
  const total = segments.reduce((sum, s) => sum + Math.max(0, s.value), 0);

  return (
    <Paper withBorder px="sm" py="xs" role="region" aria-label={ariaLabel}>
      <Stack gap={6}>
        <Group justify="space-between" align="baseline" wrap="wrap" gap="xs">
          <Text size="xs" fw={700}>
            {title}
          </Text>
          {subtitle && (
            <Text size="xs" c="dimmed">
              {subtitle}
            </Text>
          )}
        </Group>

        {/* Accessible visual composition bar */}
        <Box
          aria-hidden="true"
          style={{
            display: "flex",
            width: "100%",
            height: 10,
            borderRadius: 5,
            overflow: "hidden",
            backgroundColor: dark ? "#1e293b" : "#e2e8f0",
          }}
        >
          {total > 0 &&
            segments
              .filter((s) => s.value > 0)
              .map((seg) => {
                const pct = (seg.value / total) * 100;
                const fill = dark
                  ? SEGMENT_BAR_COLORS[seg.tone].dark
                  : SEGMENT_BAR_COLORS[seg.tone].light;
                return (
                  <Tooltip
                    key={seg.key}
                    label={`${seg.label}: ${seg.formattedValue} (${pct.toFixed(1)}%)`}
                  >
                    <Box
                      style={{
                        width: `${Math.max(pct, 1.5)}%`,
                        backgroundColor: fill,
                        transition: "width 120ms ease",
                      }}
                    />
                  </Tooltip>
                );
              })}
        </Box>

        {/* Interactive legend & filter pills */}
        <Group gap="xs" wrap="wrap">
          {segments.map((seg) => {
            const swatch = dark
              ? SEGMENT_BAR_COLORS[seg.tone].dark
              : SEGMENT_BAR_COLORS[seg.tone].light;
            const shareText =
              seg.sharePercent !== null
                ? ` (${seg.sharePercent.toFixed(1)}%)`
                : "";
            const content = (
              <Group gap={6} wrap="nowrap">
                <Box
                  aria-hidden="true"
                  style={{
                    width: 8,
                    height: 8,
                    borderRadius: 2,
                    backgroundColor: swatch,
                    flexShrink: 0,
                  }}
                />
                <Text span size="xs" fw={seg.active ? 700 : 500}>
                  {seg.label}:{" "}
                  <Text span fw={700} className="pip-tabular">
                    {seg.formattedValue}
                  </Text>
                  <Text span c="dimmed" className="pip-tabular">
                    {shareText}
                  </Text>
                </Text>
              </Group>
            );

            if (seg.onSelectFilter) {
              return (
                <Button
                  key={seg.key}
                  size="compact-xs"
                  variant={seg.active ? "light" : "subtle"}
                  aria-pressed={Boolean(seg.active)}
                  aria-label={seg.filterActionLabel ?? `Filter by ${seg.label}`}
                  onClick={seg.onSelectFilter}
                  px={6}
                >
                  {content}
                </Button>
              );
            }

            return (
              <Box key={seg.key} px={4}>
                {content}
              </Box>
            );
          })}
        </Group>
      </Stack>
    </Paper>
  );
}
