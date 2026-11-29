import { Button, Group, Text } from "@mantine/core";
import type { StoreCapabilities } from "../../domain/capabilities";
import {
  METRIC_SOURCE_GROUP_META,
  type MetricSourceGroup,
} from "../../domain/comparisonPresentation";

export type MetricSelectionPreset = "core" | "all" | "custom";

export interface CompareMetricGroupControlsProps {
  capabilities: StoreCapabilities;
  preset: MetricSelectionPreset;
  activeGroups: MetricSourceGroup[];
  visibleMetricCount: number;
  totalMetricCount: number;
  onSelectCore: () => void;
  onSelectAll: () => void;
  onToggleGroup: (group: MetricSourceGroup) => void;
}

export function CompareMetricGroupControls({
  capabilities,
  preset,
  activeGroups,
  visibleMetricCount,
  totalMetricCount,
  onSelectCore,
  onSelectAll,
  onToggleGroup,
}: CompareMetricGroupControlsProps) {
  const availableGroups: MetricSourceGroup[] = ["woocommerce"];
  if (capabilities.channels.hasGsc) availableGroups.push("gsc");
  if (capabilities.channels.hasGa4) availableGroups.push("ga4");
  if (capabilities.channels.hasAds) availableGroups.push("google_ads");

  return (
    <Group
      justify="space-between"
      align="center"
      wrap="wrap"
      gap="xs"
      role="group"
      aria-label="Metric group visibility"
    >
      <Group gap={6} wrap="wrap">
        <Button
          size="compact-xs"
          variant={preset === "core" ? "filled" : "default"}
          aria-pressed={preset === "core"}
          onClick={onSelectCore}
        >
          Core KPIs
        </Button>
        {availableGroups.map((group) => {
          const isSelected =
            preset === "all" ||
            (preset === "custom" && activeGroups.includes(group));
          return (
            <Button
              key={group}
              size="compact-xs"
              variant={isSelected ? "light" : "default"}
              aria-pressed={isSelected}
              onClick={() => onToggleGroup(group)}
            >
              {METRIC_SOURCE_GROUP_META[group].short}
            </Button>
          );
        })}
        <Button
          size="compact-xs"
          variant={preset === "all" ? "filled" : "default"}
          aria-pressed={preset === "all"}
          onClick={onSelectAll}
        >
          All ({totalMetricCount})
        </Button>
      </Group>

      <Text size="xs" c="dimmed" className="pip-tabular">
        Showing {visibleMetricCount} of {totalMetricCount} store-eligible
        metrics
      </Text>
    </Group>
  );
}
