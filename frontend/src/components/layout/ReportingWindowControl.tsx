import { Button, Group, Select, Stack, Text, TextInput } from "@mantine/core";
import { useState } from "react";
import { buildWindowEndingOn } from "../../domain/reportingWindow";
import {
  computeInclusiveDays,
  getDefaultDateWindow,
  isValidIsoDate,
  validateDateWindow,
} from "../../routing/urlState";

export interface ReportingWindowControlProps {
  dateFrom: string;
  dateTo: string;
  maxDays: number;
  defaultEndDate?: string | null;
  onChangeWindow: (dateFrom: string, dateTo: string) => void;
}

const PRESET_OPTIONS = [
  { value: "7", label: "Last 7 days" },
  { value: "14", label: "Last 14 days" },
  { value: "28", label: "Last 28 days" },
  { value: "90", label: "Last 90 days" },
  { value: "custom", label: "Custom range" },
];

function computePresetWindow(
  days: number,
  defaultEndDate?: string | null,
): { dateFrom: string; dateTo: string } {
  if (defaultEndDate && isValidIsoDate(defaultEndDate)) {
    return buildWindowEndingOn(defaultEndDate, days);
  }
  return getDefaultDateWindow(days);
}

function detectPreset(
  dateFrom: string,
  dateTo: string,
  defaultEndDate?: string | null,
): string {
  for (const days of [7, 14, 28, 90]) {
    const expected = computePresetWindow(days, defaultEndDate);
    if (expected.dateFrom === dateFrom && expected.dateTo === dateTo) {
      return String(days);
    }
  }
  return "custom";
}

interface DraftRangeState {
  baseFrom: string;
  baseTo: string;
  from: string;
  to: string;
}

/**
 * Transactional reporting-window control (F02):
 * - Presets apply immediately, aligned to the store's common processed coverage end date when available.
 * - Custom From/To edits update local draft state only until the user clicks Apply.
 * - Drafts synchronize automatically whenever authoritative URL dates change externally.
 */
export function ReportingWindowControl({
  dateFrom,
  dateTo,
  maxDays,
  defaultEndDate,
  onChangeWindow,
}: ReportingWindowControlProps) {
  const [draft, setDraft] = useState<DraftRangeState | null>(null);

  // Automatically drop stale draft whenever authoritative props change externally
  const activeDraft =
    draft && draft.baseFrom === dateFrom && draft.baseTo === dateTo
      ? draft
      : null;

  const displayedFrom = activeDraft?.from ?? dateFrom;
  const displayedTo = activeDraft?.to ?? dateTo;
  const isDirty = displayedFrom !== dateFrom || displayedTo !== dateTo;

  const candidateValidation = validateDateWindow(
    displayedFrom,
    displayedTo,
    maxDays,
  );
  const validationError = candidateValidation.valid
    ? null
    : candidateValidation.reason;

  const activePreset = isDirty
    ? "custom"
    : detectPreset(dateFrom, dateTo, defaultEndDate);
  const activeDays = computeInclusiveDays(dateFrom, dateTo);

  const updateDraft = (nextFrom: string, nextTo: string) => {
    setDraft({
      baseFrom: dateFrom,
      baseTo: dateTo,
      from: nextFrom,
      to: nextTo,
    });
  };

  const handlePresetChange = (value: string | null) => {
    if (!value || value === "custom") return;
    const days = Number(value);
    if (!Number.isFinite(days)) return;
    const next = computePresetWindow(days, defaultEndDate);
    const check = validateDateWindow(next.dateFrom, next.dateTo, maxDays);
    if (!check.valid) return;
    setDraft(null);
    onChangeWindow(next.dateFrom, next.dateTo);
  };

  const handleApply = () => {
    if (!isDirty || !candidateValidation.valid) return;
    setDraft(null);
    onChangeWindow(displayedFrom, displayedTo);
  };

  const handleCancel = () => {
    setDraft(null);
  };

  return (
    <Stack gap={4}>
      <Group gap="xs" wrap="wrap" align="flex-end">
        <Select
          aria-label="Reporting window preset"
          size="xs"
          w={136}
          value={activePreset}
          onChange={handlePresetChange}
          data={PRESET_OPTIONS}
        />
        <Group gap={6} wrap="nowrap" align="center">
          <TextInput
            aria-label="Reporting window start date"
            type="date"
            size="xs"
            w={{ base: 126, sm: 138 }}
            value={displayedFrom}
            onChange={(event) => {
              updateDraft(event.currentTarget.value, displayedTo);
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                handleApply();
              }
            }}
          />
          <Text size="xs" c="dimmed" aria-hidden="true">
            →
          </Text>
          <TextInput
            aria-label="Reporting window end date"
            type="date"
            size="xs"
            w={{ base: 126, sm: 138 }}
            value={displayedTo}
            onChange={(event) => {
              updateDraft(displayedFrom, event.currentTarget.value);
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                handleApply();
              }
            }}
          />
        </Group>
        {isDirty && (
          <Group gap={6} wrap="nowrap">
            <Button
              size="xs"
              disabled={!candidateValidation.valid}
              onClick={handleApply}
            >
              Apply
            </Button>
            <Button size="xs" variant="default" onClick={handleCancel}>
              Cancel
            </Button>
          </Group>
        )}
        <Text size="xs" c="dimmed" className="pip-tabular">
          {Number.isFinite(activeDays) ? `${activeDays}d` : ""} (max {maxDays}d)
        </Text>
      </Group>
      {validationError && (
        <Text size="xs" role="alert" c="red">
          {validationError}
        </Text>
      )}
    </Stack>
  );
}
