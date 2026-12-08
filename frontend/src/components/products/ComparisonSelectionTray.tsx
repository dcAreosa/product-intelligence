import {
  ActionIcon,
  Button,
  Group,
  Paper,
  Text,
  useComputedColorScheme,
} from "@mantine/core";
import { GitCompareArrows, X } from "lucide-react";
import { Link } from "react-router";
import { MAX_COMPARE_PRODUCTS } from "../../routing/urlState";
import { getSemanticToneColors } from "../../theme/pipTheme";
import { SemanticPill } from "../analytical/SemanticPill";
import { ProductThumbnail } from "./ProductThumbnail";

export interface SelectedProductSummary {
  canonicalId: number;
  title: string;
  sku: string | null;
  primaryThumbnailUrl?: string | null;
}

export interface ComparisonSelectionTrayProps {
  selectedIds: number[];
  metadataById: Record<number, SelectedProductSummary>;
  compareHref: string;
  returnTo: string;
  onRemove: (canonicalId: number) => void;
  onClearAll: () => void;
}

export function ComparisonSelectionTray({
  selectedIds,
  metadataById,
  compareHref,
  returnTo,
  onRemove,
  onClearAll,
}: ComparisonSelectionTrayProps) {
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";
  const accentColors = getSemanticToneColors("accent", dark);

  if (selectedIds.length === 0) {
    return null;
  }

  const canCompare = selectedIds.length >= 2;
  const atMax = selectedIds.length >= MAX_COMPARE_PRODUCTS;

  return (
    <Paper
      withBorder
      p="xs"
      role="region"
      aria-label="Comparison selection tray"
      style={{
        backgroundColor: accentColors.bg,
        borderColor: accentColors.bd,
      }}
    >
      <Group justify="space-between" align="center" wrap="wrap" gap="xs">
        <Group
          gap="xs"
          wrap="wrap"
          align="center"
          style={{ flex: "1 1 280px" }}
        >
          <SemanticPill tone={atMax ? "warn" : "accent"}>
            {selectedIds.length} / {MAX_COMPARE_PRODUCTS} selected
          </SemanticPill>

          {selectedIds.map((id) => {
            const meta = metadataById[id];
            const label = meta
              ? `${meta.sku ?? `#${id}`} · ${meta.title}`
              : `Product #${id}`;
            return (
              <Group
                key={id}
                gap={6}
                wrap="nowrap"
                px={6}
                py={2}
                style={{
                  borderRadius: 4,
                  backgroundColor: dark ? "#1e293b" : "#ffffff",
                  border: `1px solid ${accentColors.bd}`,
                  maxWidth: 235,
                }}
              >
                {meta?.primaryThumbnailUrl && (
                  <ProductThumbnail
                    src={meta.primaryThumbnailUrl}
                    size={20}
                    decorative
                    testId={`compare-tray-thumb-${id}`}
                  />
                )}
                <Text size="xs" truncate="end" style={{ maxWidth: 165 }}>
                  {label}
                </Text>
                <ActionIcon
                  size="xs"
                  variant="subtle"
                  aria-label={`Remove ${meta?.title ?? `product #${id}`} from comparison`}
                  onClick={() => onRemove(id)}
                >
                  <X size={12} />
                </ActionIcon>
              </Group>
            );
          })}

          {!canCompare && (
            <Text size="xs" style={{ color: accentColors.fg }}>
              Select 1 more same-store product to compare (or launch to add a
              peer in Compare).
            </Text>
          )}
        </Group>

        <Group gap="xs" wrap="nowrap">
          <Button
            size="xs"
            variant="subtle"
            onClick={onClearAll}
            aria-label="Clear all selected comparison products"
          >
            Clear all
          </Button>
          <Button
            component={Link}
            to={compareHref}
            state={{ returnTo, returnLabel: "Products" }}
            size="xs"
            variant={canCompare ? "filled" : "default"}
            leftSection={<GitCompareArrows size={14} />}
          >
            {canCompare
              ? `Compare Selected (${selectedIds.length})`
              : "Open Compare (1)"}
          </Button>
        </Group>
      </Group>
    </Paper>
  );
}
