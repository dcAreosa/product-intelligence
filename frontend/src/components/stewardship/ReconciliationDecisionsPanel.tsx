import {
  Alert,
  Box,
  Button,
  Code,
  Group,
  Paper,
  SegmentedControl,
  Stack,
  Table,
  Text,
  Title,
} from "@mantine/core";
import { Info } from "lucide-react";
import { useState } from "react";
import type { DecisionType } from "../../api/observability";
import {
  decodeHtmlEntities,
  formatIngestionTimestamp,
} from "../../domain/analyticalFormat";
import { translateApiError } from "../../query/errorTranslation";
import { useReconciliationDecisionsPageQuery } from "../../query/useStewardshipQueries";
import type { SemanticTone } from "../../theme/pipTheme";
import { AnalyticalState } from "../analytical/AnalyticalState";
import { SemanticPill } from "../analytical/SemanticPill";

export interface ReconciliationDecisionsPanelProps {
  sourceCode: string | null;
}

function getDecisionTone(decision: DecisionType): SemanticTone {
  if (decision === "accepted") return "ok";
  if (decision === "rejected") return "danger";
  return "neutral";
}

export function ReconciliationDecisionsPanel({
  sourceCode,
}: ReconciliationDecisionsPanelProps) {
  const [decisionFilter, setDecisionFilter] = useState<DecisionType | "">("");
  const [page, setPage] = useState(1);
  const pageSize = 20;
  const offset = (page - 1) * pageSize;

  const query = useReconciliationDecisionsPageQuery({
    decision: decisionFilter,
    sourceCode: sourceCode || null,
    limit: pageSize,
    offset,
    enabled: true,
  });

  const data = query.data;

  return (
    <Stack gap="md">
      <Paper withBorder p="md" radius="md">
        <Group justify="space-between" align="flex-start" wrap="wrap" gap="sm">
          <Box>
            <Title order={3} size="h4">
              Reconciliation Decision Audit History
            </Title>
            <Text size="sm" c="dimmed" mt={4}>
              Read-only log of explicit canonical merge, rejection, and split
              decisions. Only decisions where your session is authorized for all
              affected stores are displayed.
            </Text>
          </Box>
          <SegmentedControl
            size="xs"
            aria-label="Filter reconciliation decision type"
            value={decisionFilter}
            onChange={(val) => {
              setDecisionFilter(val as DecisionType | "");
              setPage(1);
            }}
            data={[
              { label: "All", value: "" },
              { label: "Accepted", value: "accepted" },
              { label: "Rejected", value: "rejected" },
              { label: "Reassigned", value: "reassigned" },
            ]}
          />
        </Group>

        <Alert
          mt="sm"
          variant="light"
          color="gray"
          icon={<Info size={16} aria-hidden="true" />}
          title="Out-of-band CLI reconciliation & cache refresh"
        >
          <Text size="xs">
            Reconciliation mutations are executed strictly via CLI (
            <Code>accept-candidate</Code>, <Code>reject-candidate</Code>,{" "}
            <Code>split-product</Code>). Backend readers reflect committed
            changes immediately (including automatic GSC lookup index
            invalidation); use <strong>Refresh from API</strong> in the
            provenance drawer or reload the page to clear browser query caches.
          </Text>
        </Alert>
      </Paper>

      {query.isLoading ? (
        <AnalyticalState
          kind="loading"
          title="Loading reconciliation decision history…"
          description="Fetching audited reconciliation decisions within your authorized store scope."
        />
      ) : query.isError ? (
        <AnalyticalState
          kind="error"
          title="Could not load reconciliation decision history"
          error={translateApiError(query.error)}
          actionLabel="Retry"
          onAction={() => void query.refetch()}
        />
      ) : !data || data.items.length === 0 ? (
        <AnalyticalState
          kind="empty"
          title="No reconciliation decisions recorded"
          description="No accepted, rejected, or reassigned canonical decisions match the current filter and store scope."
        />
      ) : (
        <Paper withBorder p="md" radius="md">
          <Table.ScrollContainer minWidth={720}>
            <Table striped highlightOnHover withTableBorder fz="xs">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>ID</Table.Th>
                  <Table.Th>Decision</Table.Th>
                  <Table.Th>Affected Sources</Table.Th>
                  <Table.Th>Product / Candidate</Table.Th>
                  <Table.Th>Canonical Transition</Table.Th>
                  <Table.Th>Actor &amp; Timestamp</Table.Th>
                  <Table.Th>Rationale</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {data.items.map((item) => (
                  <Table.Tr key={item.id}>
                    <Table.Td ff="monospace">#{item.id}</Table.Td>
                    <Table.Td>
                      <SemanticPill tone={getDecisionTone(item.decision)}>
                        {item.decision}
                      </SemanticPill>
                    </Table.Td>
                    <Table.Td>
                      <Group gap={4} wrap="wrap">
                        {item.affected_source_codes.map((sc) => (
                          <Code key={sc}>{sc}</Code>
                        ))}
                      </Group>
                    </Table.Td>
                    <Table.Td>
                      <Stack gap={2}>
                        {item.candidate_id !== null && (
                          <Text size="xs" ff="monospace">
                            cand#{item.candidate_id}
                            {item.candidate_rule_name
                              ? ` (${item.candidate_rule_name})`
                              : ""}
                          </Text>
                        )}
                        {item.source_product_id !== null && (
                          <Text size="xs" c="dimmed">
                            sp#{item.source_product_id}
                            {item.source_sku ? ` · ${item.source_sku}` : ""}
                            {item.source_title
                              ? ` · ${decodeHtmlEntities(item.source_title)}`
                              : ""}
                          </Text>
                        )}
                      </Stack>
                    </Table.Td>
                    <Table.Td ff="monospace">
                      {item.previous_canonical_product_id !== null ||
                      item.target_canonical_product_id !== null
                        ? `cp#${item.previous_canonical_product_id ?? "—"} → cp#${item.target_canonical_product_id ?? "—"}`
                        : "—"}
                    </Table.Td>
                    <Table.Td>
                      <Stack gap={2}>
                        <Text size="xs" fw={600}>
                          {item.decided_by}
                        </Text>
                        <Text size="xs" c="dimmed">
                          {formatIngestionTimestamp(item.decided_at)}
                        </Text>
                      </Stack>
                    </Table.Td>
                    <Table.Td>
                      <Text size="xs" c="dimmed">
                        {item.reason ?? "—"}
                      </Text>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>

          <Group justify="space-between" mt="sm">
            <Text size="xs" c="dimmed">
              Showing {offset + 1}–{offset + data.items.length} of {data.total}{" "}
              decisions
            </Text>
            <Group gap="xs">
              <Button
                size="xs"
                variant="default"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                Previous
              </Button>
              <Button
                size="xs"
                variant="default"
                disabled={!data.has_more}
                onClick={() => setPage((p) => p + 1)}
              >
                Next
              </Button>
            </Group>
          </Group>
        </Paper>
      )}
    </Stack>
  );
}
