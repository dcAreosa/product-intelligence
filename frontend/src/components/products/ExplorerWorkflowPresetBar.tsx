import { Button, Group, Text } from "@mantine/core";
import { Sparkles } from "lucide-react";
import type {
  AssortmentScope,
  IntelligenceSortField,
  SortDirection,
} from "../../api/intelligence";
import type { StoreCapabilities } from "../../domain/capabilities";
import {
  EXPLORER_WORKFLOW_PRESETS,
  type ExplorerWorkflowPreset,
  formatMissingChannelsTooltip,
  getMissingChannelsForPreset,
  matchesWorkflowPreset,
} from "../../domain/explorerWorkflows";

export interface ExplorerWorkflowPresetBarProps {
  capabilities: StoreCapabilities;
  assortment: AssortmentScope;
  stock: string | null;
  metricFilters: readonly string[];
  sortBy: IntelligenceSortField;
  sortDir: SortDirection;
  onApplyPreset: (preset: ExplorerWorkflowPreset) => void;
}

export function ExplorerWorkflowPresetBar({
  capabilities,
  assortment,
  stock,
  metricFilters,
  sortBy,
  sortDir,
  onApplyPreset,
}: ExplorerWorkflowPresetBarProps) {
  return (
    <Group
      gap={6}
      wrap="wrap"
      align="center"
      role="region"
      aria-label="Commercial workflow presets"
    >
      <Group gap={4} wrap="nowrap">
        <Sparkles size={13} aria-hidden="true" />
        <Text size="xs" fw={600} c="dimmed">
          Workflows:
        </Text>
      </Group>

      {EXPLORER_WORKFLOW_PRESETS.map((preset) => {
        const missing = getMissingChannelsForPreset(preset, capabilities);
        const disabled = missing.length > 0;
        const active =
          !disabled &&
          matchesWorkflowPreset(preset, {
            assortment,
            stock,
            metricFilters,
            sortBy,
            sortDir,
          });
        const tooltipLabel = disabled
          ? formatMissingChannelsTooltip(missing)
          : preset.description;

        return (
          <Button
            key={preset.id}
            size="compact-xs"
            variant={active ? "filled" : "default"}
            disabled={disabled}
            aria-pressed={active}
            title={tooltipLabel}
            data-testid={`workflow-preset-${preset.id}`}
            onClick={() => onApplyPreset(preset)}
          >
            {preset.label}
          </Button>
        );
      })}
    </Group>
  );
}
