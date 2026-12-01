import {
  Button,
  Group,
  Paper,
  Stack,
  Text,
  TextInput,
  Tooltip,
} from "@mantine/core";
import { Check, Plus, Search } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { UnifiedProductListItem } from "../../api/intelligence";
import {
  decodeHtmlEntities,
  formatAnalyticalValue,
} from "../../domain/analyticalFormat";
import { useUnifiedProductsQuery } from "../../query/useProductQueries";
import { MAX_COMPARE_PRODUCTS } from "../../routing/urlState";
import { SemanticPill } from "../analytical/SemanticPill";
import { ProductThumbnail } from "../products/ProductThumbnail";

export interface CompareProductPickerProps {
  mode: "multi" | "single";
  sourceCode: string;
  storeName: string;
  dateFrom: string;
  dateTo: string;
  selectedIds: number[];
  onSelect: (item: UnifiedProductListItem) => void;
  title?: string;
  description?: string;
}

export function CompareProductPicker({
  mode,
  sourceCode,
  storeName,
  dateFrom,
  dateTo,
  selectedIds,
  onSelect,
  title,
  description,
}: CompareProductPickerProps) {
  const [draft, setDraft] = useState("");
  const [committedQ, setCommittedQ] = useState("");
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    setDraft("");
    setCommittedQ("");
  }, [sourceCode]);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
      }
    };
  }, []);

  const handleChange = (val: string) => {
    setDraft(val);
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
    }
    const trimmed = val.trim();
    timerRef.current = window.setTimeout(() => {
      timerRef.current = null;
      setCommittedQ(trimmed);
    }, 250);
  };

  const query = useUnifiedProductsQuery({
    sourceCode,
    dateFrom,
    dateTo,
    q: committedQ,
    sortBy: "title",
    sortDir: "asc",
    page: 1,
    pageSize: 10,
    enabled: Boolean(sourceCode),
  });

  const selectedSet = new Set(selectedIds);
  const atMax = mode === "multi" && selectedIds.length >= MAX_COMPARE_PRODUCTS;

  return (
    <Paper
      withBorder
      p="sm"
      role="region"
      aria-label="Same-store product picker"
    >
      <Stack gap="xs">
        <Group justify="space-between" align="center" wrap="wrap" gap="xs">
          <div>
            <Text size="xs" fw={700}>
              {title ??
                (mode === "multi"
                  ? `Add same-store products to compare (${storeName})`
                  : `Select target product in ${storeName}`)}
            </Text>
            {description && (
              <Text size="xs" c="dimmed">
                {description}
              </Text>
            )}
          </div>
          {mode === "multi" && (
            <SemanticPill tone={atMax ? "warn" : "neutral"}>
              {selectedIds.length} / {MAX_COMPARE_PRODUCTS} selected
            </SemanticPill>
          )}
        </Group>

        <TextInput
          aria-label="Search same-store products to compare"
          placeholder={`Search products in ${storeName} by title, SKU, or ID…`}
          size="xs"
          value={draft}
          onChange={(e) => handleChange(e.currentTarget.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              if (timerRef.current !== null) {
                window.clearTimeout(timerRef.current);
                timerRef.current = null;
              }
              setCommittedQ(draft.trim());
            }
          }}
          leftSection={<Search size={14} />}
        />

        {query.isPending ? (
          <Text size="xs" c="dimmed">
            Loading eligible products in {storeName}…
          </Text>
        ) : query.isError ? (
          <Text size="xs" c="dimmed">
            Unable to search store products right now.
          </Text>
        ) : query.data && query.data.items.length > 0 ? (
          <Stack gap={6}>
            {query.data.items.map((item) => {
              const titleDecoded = decodeHtmlEntities(item.canonical_title);
              const isSelected = selectedSet.has(item.canonical_product_id);
              const isDisabled =
                mode === "multi" ? isSelected || atMax : isSelected;
              const button = (
                <Button
                  size="compact-xs"
                  variant={isSelected ? "light" : "default"}
                  disabled={isDisabled}
                  leftSection={
                    isSelected ? <Check size={12} /> : <Plus size={12} />
                  }
                  onClick={() => onSelect(item)}
                  aria-label={
                    isSelected
                      ? `${titleDecoded} already selected`
                      : mode === "multi"
                        ? `Add ${titleDecoded} to comparison`
                        : `Select ${titleDecoded} as comparison target`
                  }
                >
                  {isSelected
                    ? "Selected"
                    : mode === "multi"
                      ? "Add"
                      : "Select"}
                </Button>
              );

              return (
                <Group
                  key={item.source_product_id}
                  justify="space-between"
                  align="center"
                  wrap="wrap"
                  gap="xs"
                  py={4}
                  px="xs"
                  style={{
                    borderRadius: 4,
                    border: "1px solid var(--mantine-color-default-border)",
                  }}
                >
                  <Group
                    gap="xs"
                    wrap="nowrap"
                    align="center"
                    style={{ minWidth: 0, flex: "1 1 200px" }}
                  >
                    <ProductThumbnail
                      src={item.primary_thumbnail_url}
                      size={40}
                      decorative
                      testId={`picker-thumb-${item.source_product_id}`}
                    />
                    <Stack gap={1} style={{ minWidth: 0, flex: 1 }}>
                      <Text size="xs" fw={600} lineClamp={1}>
                        {titleDecoded}
                      </Text>
                      <Group gap={6} wrap="wrap">
                        <Text size="xs" ff="monospace" c="dimmed">
                          {item.sku ?? "NO-SKU"} · #{item.external_id}
                        </Text>
                        <Text size="xs" c="dimmed" className="pip-tabular">
                          ·{" "}
                          {formatAnalyticalValue(
                            item.price_amount,
                            "currency",
                            item.currency,
                          )}
                        </Text>
                      </Group>
                    </Stack>
                  </Group>
                  {atMax && !isSelected ? (
                    <Tooltip
                      label={`Maximum ${MAX_COMPARE_PRODUCTS} products selected`}
                    >
                      <span>{button}</span>
                    </Tooltip>
                  ) : (
                    button
                  )}
                </Group>
              );
            })}
          </Stack>
        ) : (
          <Text size="xs" c="dimmed">
            No eligible products matched &ldquo;{committedQ}&rdquo; in{" "}
            {storeName}.
          </Text>
        )}
      </Stack>
    </Paper>
  );
}
