import type { MatchCandidateItem } from "../api/observability";

export type CliCommandAction =
  "accept" | "reject" | "split_left" | "split_right";

/**
 * Pure, non-executing operator CLI command builder matching
 * `backend/src/product_intelligence/cli.py`.
 */
export function buildCandidateCliCommand(
  candidate: Pick<MatchCandidateItem, "id" | "left_id" | "right_id">,
  action: CliCommandAction,
): string {
  switch (action) {
    case "accept":
      return `cd backend && uv run python -m product_intelligence.cli accept-candidate ${candidate.id} --reason "Verified cross-store match"`;
    case "reject":
      return `cd backend && uv run python -m product_intelligence.cli reject-candidate ${candidate.id} --reason "Not the same product"`;
    case "split_left":
      return `cd backend && uv run python -m product_intelligence.cli split-product ${candidate.left_id} --reason "Detach incorrect canonical link"`;
    case "split_right":
      return `cd backend && uv run python -m product_intelligence.cli split-product ${candidate.right_id} --reason "Detach incorrect canonical link"`;
  }
}
