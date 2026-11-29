import {
  Button,
  Code,
  Group,
  SegmentedControl,
  Stack,
  Text,
} from "@mantine/core";
import { Check, Copy, Terminal } from "lucide-react";
import { useMemo, useState } from "react";
import type { MatchCandidateItem } from "../../api/observability";
import {
  type CliCommandAction,
  buildCandidateCliCommand,
} from "../../domain/stewardshipCli";

export interface CandidateCliHelperProps {
  candidate: MatchCandidateItem;
}

export function CandidateCliHelper({ candidate }: CandidateCliHelperProps) {
  const defaultAction: CliCommandAction =
    candidate.status === "accepted" ? "split_right" : "accept";
  const [action, setAction] = useState<CliCommandAction>(defaultAction);
  const [copyState, setCopyState] = useState<"idle" | "copied" | "failed">(
    "idle",
  );
  const [copyMessage, setCopyMessage] = useState<string>("");

  const actionOptions = useMemo(() => {
    if (candidate.status === "accepted") {
      return [
        { value: "split_left", label: `Split Left (#${candidate.left_id})` },
        { value: "split_right", label: `Split Right (#${candidate.right_id})` },
      ];
    }
    return [
      { value: "accept", label: "Accept Candidate" },
      { value: "reject", label: "Reject Candidate" },
    ];
  }, [candidate.status, candidate.left_id, candidate.right_id]);

  const effectiveAction: CliCommandAction = actionOptions.some(
    (opt) => opt.value === action,
  )
    ? action
    : defaultAction;

  const command = useMemo(
    () => buildCandidateCliCommand(candidate, effectiveAction),
    [candidate, effectiveAction],
  );

  const handleCopy = async () => {
    try {
      if (
        typeof navigator === "undefined" ||
        !navigator.clipboard ||
        typeof navigator.clipboard.writeText !== "function"
      ) {
        throw new Error(
          "Clipboard API is not available in this browser context.",
        );
      }
      await navigator.clipboard.writeText(command);
      setCopyState("copied");
      setCopyMessage("Copied CLI command to clipboard.");
    } catch {
      setCopyState("failed");
      setCopyMessage(
        "Clipboard copy failed — select and copy the command below manually.",
      );
    }
  };

  return (
    <Stack gap={6}>
      <Group justify="space-between" align="center" wrap="wrap" gap="xs">
        <Group gap={6} align="center">
          <Terminal size={14} />
          <Text size="xs" fw={600}>
            Operator CLI Command (Non-Executing)
          </Text>
        </Group>
        <Group gap="xs" wrap="wrap">
          <SegmentedControl
            size="xs"
            aria-label={`CLI action for candidate ${candidate.id}`}
            value={effectiveAction}
            onChange={(val) => {
              setAction(val as CliCommandAction);
              setCopyState("idle");
              setCopyMessage("");
            }}
            data={actionOptions}
          />
          <Button
            size="xs"
            variant={copyState === "copied" ? "light" : "default"}
            leftSection={
              copyState === "copied" ? <Check size={13} /> : <Copy size={13} />
            }
            onClick={() => void handleCopy()}
          >
            {copyState === "copied" ? "Copied" : "Copy CLI"}
          </Button>
        </Group>
      </Group>

      <Code
        block
        tabIndex={0}
        data-testid={`cli-command-${candidate.id}`}
        style={{ whiteSpace: "pre-wrap", wordBreak: "break-all" }}
      >
        {command}
      </Code>

      {copyMessage && (
        <Text
          size="xs"
          role="status"
          c={copyState === "failed" ? "red" : "dimmed"}
        >
          {copyMessage}
        </Text>
      )}
    </Stack>
  );
}
