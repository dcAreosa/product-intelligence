import { apiGet } from "./client";
import type { components } from "./generated/schema";

export type LivenessResponse = components["schemas"]["LivenessResponse"];
export type ReadinessResponse = components["schemas"]["ReadinessResponse"];

export async function fetchLiveness(
  signal?: AbortSignal,
): Promise<LivenessResponse> {
  const { data } = await apiGet<LivenessResponse>("/api/v1/health/live", {
    signal,
  });
  return data;
}

export async function fetchReadiness(
  signal?: AbortSignal,
): Promise<ReadinessResponse> {
  const { data } = await apiGet<ReadinessResponse>("/api/v1/health/ready", {
    signal,
    acceptStatuses: [503],
  });
  return data;
}
