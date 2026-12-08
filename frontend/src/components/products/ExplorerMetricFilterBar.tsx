import {
  Badge,
  Button,
  Collapse,
  Group,
  Select,
  Stack,
  Text,
  TextInput,
} from "@mantine/core";
import { Plus, SlidersHorizontal, X } from "lucide-react";
import { useMemo, useState } from "react";
import type { ExplorerFilterOperator } from "../../api/intelligence";
import type { StoreCapabilities } from "../../domain/capabilities";

export interface ExplorerFilterMetricMeta {
  id: string;
  label: string;
  group: "Commercial" | "Organic (GSC)" | "Behavioral (GA4)" | "Paid (Ads)";
  source: "woocommerce" | "gsc" | "ga4" | "google_ads";
  unit: "currency" | "count" | "decimal" | "ratio" | "rank" | "roas";
}

const EXPLORER_FILTER_METRICS: readonly ExplorerFilterMetricMeta[] = [
  {
    id: "woo_price",
    label: "Snapshot Price",
    group: "Commercial",
    source: "woocommerce",
    unit: "currency",
  },
  {
    id: "woo_stock_quantity",
    label: "Stock Quantity",
    group: "Commercial",
    source: "woocommerce",
    unit: "count",
  },
  {
    id: "gsc_impressions",
    label: "GSC Impressions",
    group: "Organic (GSC)",
    source: "gsc",
    unit: "count",
  },
  {
    id: "gsc_clicks",
    label: "GSC Clicks",
    group: "Organic (GSC)",
    source: "gsc",
    unit: "count",
  },
  {
    id: "gsc_ctr",
    label: "GSC CTR (%)",
    group: "Organic (GSC)",
    source: "gsc",
    unit: "ratio",
  },
  {
    id: "gsc_avg_position",
    label: "GSC Avg Position",
    group: "Organic (GSC)",
    source: "gsc",
    unit: "rank",
  },
  {
    id: "ga4_items_viewed",
    label: "GA4 Items Viewed",
    group: "Behavioral (GA4)",
    source: "ga4",
    unit: "count",
  },
  {
    id: "ga4_items_added_to_cart",
    label: "GA4 Add to Cart",
    group: "Behavioral (GA4)",
    source: "ga4",
    unit: "count",
  },
  {
    id: "ga4_items_purchased",
    label: "GA4 Items Purchased",
    group: "Behavioral (GA4)",
    source: "ga4",
    unit: "count",
  },
  {
    id: "ga4_item_revenue",
    label: "GA4 Item Revenue",
    group: "Behavioral (GA4)",
    source: "ga4",
    unit: "currency",
  },
  {
    id: "ads_cost",
    label: "Ads Shopping Spend",
    group: "Paid (Ads)",
    source: "google_ads",
    unit: "currency",
  },
  {
    id: "ads_impressions",
    label: "Ads Impressions",
    group: "Paid (Ads)",
    source: "google_ads",
    unit: "count",
  },
  {
    id: "ads_clicks",
    label: "Ads Clicks",
    group: "Paid (Ads)",
    source: "google_ads",
    unit: "count",
  },
  {
    id: "ads_conversions",
    label: "Ads Conversions",
    group: "Paid (Ads)",
    source: "google_ads",
    unit: "decimal",
  },
  {
    id: "ads_conversion_value",
    label: "Ads Conv. Value",
    group: "Paid (Ads)",
    source: "google_ads",
    unit: "currency",
  },
  {
    id: "ads_roas",
    label: "Ads ROAS",
    group: "Paid (Ads)",
    source: "google_ads",
    unit: "roas",
  },
  {
    id: "ads_cpc",
    label: "Ads Avg CPC",
    group: "Paid (Ads)",
    source: "google_ads",
    unit: "currency",
  },
  {
    id: "ads_ctr",
    label: "Ads CTR (%)",
    group: "Paid (Ads)",
    source: "google_ads",
    unit: "ratio",
  },
];

const METRIC_META_BY_ID = new Map(
  EXPLORER_FILTER_METRICS.map((m) => [m.id, m]),
);

const OPERATOR_OPTIONS: Array<{
  value: ExplorerFilterOperator;
  label: string;
}> = [
  { value: "gte", label: "Min (≥)" },
  { value: "lte", label: "Max (≤)" },
  { value: "has_value", label: "Has a value" },
  { value: "no_value", label: "No value available" },
];

function formatExplorerFilterChipLabel(
  token: string,
  currency = "EUR",
): string {
  const parts = token.split(":");
  const metricId = parts[0] ?? token;
  const op = parts[1] ?? "";
  const rawVal = parts[2];
  const meta = METRIC_META_BY_ID.get(metricId);
  const name = meta?.label ?? metricId;
  if (op === "has_value") return `${name}: Has a value`;
  if (op === "no_value") return `${name}: No value available`;
  const opSymbol = op === "gte" ? "≥" : op === "lte" ? "≤" : op;
  if (!rawVal) return `${name} ${opSymbol}`;
  if (meta?.unit === "ratio") {
    const pct = Number(rawVal) * 100;
    return `${name.replace(" (%)", "")} ${opSymbol} ${Number.isFinite(pct) ? pct.toFixed(2) : rawVal}%`;
  }
  if (meta?.unit === "currency") {
    return `${name} ${opSymbol} ${rawVal} ${currency}`;
  }
  if (meta?.unit === "roas") {
    return `${name} ${opSymbol} ${rawVal}x`;
  }
  return `${name} ${opSymbol} ${rawVal}`;
}

export interface ExplorerMetricFilterBarProps {
  capabilities: StoreCapabilities;
  currency?: string;
  activeFilters: string[];
  onChangeFilters: (nextFilters: string[]) => void;
  hideClearAll?: boolean;
}

export function ExplorerMetricFilterBar({
  capabilities,
  currency = "EUR",
  activeFilters,
  onChangeFilters,
  hideClearAll = false,
}: ExplorerMetricFilterBarProps) {
  const [opened, setOpened] = useState(false);
  const [selectedMetricId, setSelectedMetricId] = useState<string>("woo_price");
  const [selectedOperator, setSelectedOperator] =
    useState<ExplorerFilterOperator>("gte");
  const [rawInputValue, setRawInputValue] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);

  const availableMetrics = useMemo(
    () =>
      EXPLORER_FILTER_METRICS.filter((m) => {
        if (m.source === "woocommerce") return true;
        if (m.source === "gsc") return capabilities.channels.hasGsc;
        if (m.source === "ga4") return capabilities.channels.hasGa4;
        if (m.source === "google_ads") return capabilities.channels.hasAds;
        return true;
      }),
    [
      capabilities.channels.hasGsc,
      capabilities.channels.hasGa4,
      capabilities.channels.hasAds,
    ],
  );

  const selectData = useMemo(() => {
    const groups = new Map<string, Array<{ value: string; label: string }>>();
    for (const m of availableMetrics) {
      const list = groups.get(m.group) ?? [];
      list.push({ value: m.id, label: m.label });
      groups.set(m.group, list);
    }
    return Array.from(groups.entries()).map(([group, items]) => ({
      group,
      items,
    }));
  }, [availableMetrics]);

  const effectiveMetricId = availableMetrics.some(
    (m) => m.id === selectedMetricId,
  )
    ? selectedMetricId
    : (availableMetrics[0]?.id ?? "woo_price");
  const activeMeta = METRIC_META_BY_ID.get(effectiveMetricId);
  const needsValue = selectedOperator === "gte" || selectedOperator === "lte";

  const handleAddCondition = () => {
    setValidationError(null);
    let token: string;

    if (needsValue) {
      const trimmed = rawInputValue.trim();
      if (!trimmed) {
        setValidationError("Enter a numeric bound.");
        return;
      }
      const parsedNum = Number(trimmed);
      if (!Number.isFinite(parsedNum) || parsedNum < 0) {
        setValidationError("Bound must be a non-negative number.");
        return;
      }
      if (activeMeta?.unit === "ratio") {
        if (parsedNum > 100) {
          setValidationError("CTR percentage must be between 0 and 100.");
          return;
        }
        const ratioVal = Number((parsedNum / 100).toFixed(6));
        token = `${effectiveMetricId}:${selectedOperator}:${ratioVal}`;
      } else {
        token = `${effectiveMetricId}:${selectedOperator}:${trimmed}`;
      }
    } else {
      token = `${effectiveMetricId}:${selectedOperator}`;
    }

    // Prevent contradictory combinations on the same metric
    const existingForMetric = activeFilters
      .map((f) => f.split(":"))
      .filter((p) => p[0] === effectiveMetricId);

    if (
      selectedOperator === "no_value" &&
      existingForMetric.some((p) => p[1] !== "no_value")
    ) {
      setValidationError(
        "Remove existing value/range conditions on this metric before requiring No value available.",
      );
      return;
    }
    if (
      selectedOperator !== "no_value" &&
      existingForMetric.some((p) => p[1] === "no_value")
    ) {
      setValidationError(
        "Remove the No value available condition on this metric first.",
      );
      return;
    }
    if (needsValue) {
      const newVal = Number(token.split(":")[2]);
      for (const p of existingForMetric) {
        if (
          selectedOperator === "gte" &&
          p[1] === "lte" &&
          newVal > Number(p[2])
        ) {
          setValidationError("Minimum bound cannot exceed the active maximum.");
          return;
        }
        if (
          selectedOperator === "lte" &&
          p[1] === "gte" &&
          newVal < Number(p[2])
        ) {
          setValidationError(
            "Maximum bound cannot be below the active minimum.",
          );
          return;
        }
      }
    }

    // Replace existing same-metric same-operator condition cleanly
    const deduped = activeFilters.filter((f) => {
      const p = f.split(":");
      return !(p[0] === effectiveMetricId && p[1] === selectedOperator);
    });
    onChangeFilters([...deduped, token]);
    setRawInputValue("");
  };

  const handleRemoveCondition = (tokenToRemove: string) => {
    onChangeFilters(activeFilters.filter((f) => f !== tokenToRemove));
  };

  const valuePlaceholder =
    activeMeta?.unit === "ratio"
      ? "e.g. 2.5 (%)"
      : activeMeta?.unit === "currency"
        ? `e.g. 50 (${currency})`
        : activeMeta?.unit === "roas"
          ? "e.g. 2.0 (x)"
          : "e.g. 10";

  return (
    <Stack gap={6}>
      <Group gap="xs" wrap="wrap" align="center">
        <Button
          size="xs"
          variant={opened || activeFilters.length > 0 ? "light" : "default"}
          leftSection={<SlidersHorizontal size={13} />}
          aria-expanded={opened}
          onClick={() => setOpened((v) => !v)}
        >
          Metric filters
          {activeFilters.length > 0 ? ` (${activeFilters.length})` : ""}
        </Button>

        {activeFilters.map((token) => (
          <Badge
            key={token}
            size="sm"
            variant="light"
            radius="sm"
            tt="none"
            rightSection={
              <Button
                size="compact-xs"
                variant="subtle"
                p={0}
                h={14}
                w={14}
                aria-label={`Remove filter ${formatExplorerFilterChipLabel(token, currency)}`}
                onClick={() => handleRemoveCondition(token)}
              >
                <X size={11} />
              </Button>
            }
          >
            {formatExplorerFilterChipLabel(token, currency)}
          </Badge>
        ))}

        {activeFilters.length > 0 && !hideClearAll && (
          <Button
            size="compact-xs"
            variant="subtle"
            onClick={() => onChangeFilters([])}
          >
            Clear metric filters
          </Button>
        )}
      </Group>

      <Collapse in={opened}>
        <Stack
          gap={6}
          p="xs"
          style={{
            border: "1px solid var(--mantine-color-default-border)",
            borderRadius: "var(--mantine-radius-sm)",
          }}
        >
          <Group gap="xs" wrap="wrap" align="flex-end">
            <Select
              label="Metric"
              aria-label="Filter metric"
              size="xs"
              w={{ base: "100%", sm: 210 }}
              searchable
              value={effectiveMetricId}
              onChange={(val) => {
                if (val) setSelectedMetricId(val);
                setValidationError(null);
              }}
              data={selectData}
            />

            <Select
              label="Condition"
              aria-label="Filter condition"
              size="xs"
              w={{ base: "48%", sm: 140 }}
              value={selectedOperator}
              onChange={(val) => {
                if (val) setSelectedOperator(val as ExplorerFilterOperator);
                setValidationError(null);
              }}
              data={OPERATOR_OPTIONS}
            />

            {needsValue && (
              <TextInput
                label="Value"
                aria-label="Filter numeric value"
                size="xs"
                w={{ base: "48%", sm: 130 }}
                placeholder={valuePlaceholder}
                value={rawInputValue}
                onChange={(e) => {
                  setRawInputValue(e.currentTarget.value);
                  setValidationError(null);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    handleAddCondition();
                  }
                }}
              />
            )}

            <Button
              size="xs"
              variant="filled"
              leftSection={<Plus size={13} />}
              onClick={handleAddCondition}
            >
              Add filter
            </Button>
          </Group>

          {validationError ? (
            <Text size="xs" c="red" role="alert">
              {validationError}
            </Text>
          ) : (
            <Text size="xs" c="dimmed">
              All conditions combine with AND. Numeric bounds never match null
              values. &ldquo;Has a value&rdquo; / &ldquo;No value
              available&rdquo; filter on metric availability (null may reflect
              missing observations, undefined ratios, unconfigured sources, or
              withheld values).
            </Text>
          )}
        </Stack>
      </Collapse>
    </Stack>
  );
}
