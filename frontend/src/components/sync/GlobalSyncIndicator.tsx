import { Button, Text, Tooltip } from "@mantine/core";
import {
  AlertTriangle,
  CheckCircle2,
  CloudOff,
  Loader2,
  PauseCircle,
} from "lucide-react";
import { Link } from "react-router";
import type { SyncOperationalStatusResponse } from "../../api/sync";

export interface GlobalSyncIndicatorProps {
  href: string;
  data: SyncOperationalStatusResponse | undefined;
  isLoading: boolean;
  isError: boolean;
}

export function GlobalSyncIndicator({
  href,
  data,
  isLoading,
  isError,
}: GlobalSyncIndicatorProps) {
  let color: string = "gray";
  let label = "Sources";
  let tooltip = "Open Data Sources operational workspace";
  let icon = <CheckCircle2 size={14} aria-hidden="true" />;

  if (isError) {
    color = "red";
    label = "Sync status N/A";
    tooltip =
      "Operational synchronization status endpoint is currently unreachable. Click to open Data Sources.";
    icon = <CloudOff size={14} aria-hidden="true" />;
  } else if (isLoading && !data) {
    color = "gray";
    label = "Sources…";
    tooltip = "Checking operational synchronization status";
    icon = <Loader2 size={14} aria-hidden="true" />;
  } else if (data && data.worker_runtime) {
    if (data.overall_status === "attention_required") {
      color = "red";
      label = `Sync attention (${data.attention_dataset_count})`;
      tooltip = `${data.attention_dataset_count} dataset(s) require operational attention. Click to inspect Data Sources.`;
      icon = <AlertTriangle size={14} aria-hidden="true" />;
    } else if (data.overall_status === "syncing") {
      color = "indigo";
      label = `Syncing (${data.active_job_count})`;
      tooltip = `${data.running_job_count} running, ${data.queued_job_count} queued. Click to view active synchronization.`;
      icon = <Loader2 size={14} aria-hidden="true" />;
    } else if (data.overall_status === "worker_unavailable") {
      color = "yellow";
      if (data.worker_runtime.status === "gracefully_stopped") {
        label = "Worker stopped";
        tooltip =
          "Stored analytical data remains available, but the background synchronization worker is gracefully stopped. Click to inspect Data Sources.";
      } else if (data.worker_runtime.status === "stale") {
        label = "Worker stale";
        tooltip =
          "Stored analytical data remains available, but worker heartbeat evidence is stale. Click to inspect Data Sources.";
      } else {
        label = "Worker unconfirmed";
        tooltip =
          "Stored analytical data remains available, but no live worker runtime heartbeat has been observed yet. Click to inspect Data Sources.";
      }
      icon = <PauseCircle size={14} aria-hidden="true" />;
    } else {
      color = "teal";
      label = "Sources OK";
      tooltip = `${data.configured_dataset_count} configured datasets healthy; worker ${data.worker_runtime.status.replace("_", " ")}. Click to open Data Sources.`;
      icon = <CheckCircle2 size={14} aria-hidden="true" />;
    }
  }

  return (
    <Tooltip label={tooltip} multiline maw={280}>
      <Button
        component={Link}
        to={href}
        size="xs"
        variant="default"
        leftSection={
          <Text
            span
            c={
              color === "teal"
                ? "teal.8"
                : color === "yellow"
                  ? "orange.8"
                  : color
            }
            lh={1}
          >
            {icon}
          </Text>
        }
        aria-label={`Data Sources status: ${label}`}
        data-testid="global-sync-indicator"
      >
        <Text span size="xs" fw={600} visibleFrom="sm">
          {label}
        </Text>
      </Button>
    </Tooltip>
  );
}
