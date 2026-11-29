import { ApiError, type ApiValidationErrorItem } from "../api/client";

export type ApiErrorKind =
  | "unauthorized"
  | "forbidden"
  | "validation"
  | "not_found"
  | "timeout"
  | "unavailable"
  | "network"
  | "unknown";

export interface TranslatedApiError {
  kind: ApiErrorKind;
  title: string;
  detail: string;
  status?: number;
  code?: string;
  requestId?: string;
  validationErrors?: ApiValidationErrorItem[];
  retryable: boolean;
}

export function translateApiError(error: unknown): TranslatedApiError {
  if (error instanceof ApiError) {
    const base = {
      status: error.status,
      code: error.code,
      requestId: error.requestId,
      validationErrors: error.validationErrors,
    };

    if (error.status === 401) {
      return {
        ...base,
        kind: "unauthorized",
        title: "Authentication required",
        detail:
          error.detail ??
          "Your session or bearer token is missing or invalid for this PIP API endpoint.",
        retryable: false,
      };
    }

    if (error.status === 403) {
      return {
        ...base,
        kind: "forbidden",
        title: "Access restricted",
        detail:
          error.detail ??
          "Your principal context is not authorized to access the requested store, property, or resource.",
        retryable: false,
      };
    }

    if (error.status === 404) {
      return {
        ...base,
        kind: "not_found",
        title: "Resource not found",
        detail:
          error.detail ??
          "The requested product, store, or analytical record does not exist in this scope.",
        retryable: false,
      };
    }

    if (error.status === 400 || error.status === 422) {
      return {
        ...base,
        kind: "validation",
        title: "Invalid query parameters",
        detail:
          error.detail ??
          "One or more reporting-window, filter, or identifier parameters were rejected by the API.",
        retryable: false,
      };
    }

    if (error.status === 504 || error.code === "query_timeout") {
      return {
        ...base,
        kind: "timeout",
        title: "Analytical query timed out",
        detail:
          error.detail ??
          "The database statement timeout was reached. Try narrowing the reporting window or refreshing.",
        retryable: true,
      };
    }

    if (error.status >= 500) {
      return {
        ...base,
        kind: "unavailable",
        title: "PIP API temporarily unavailable",
        detail:
          error.detail ??
          `The backend returned HTTP ${error.status}. Verify the API service and PostgreSQL connectivity.`,
        retryable: true,
      };
    }

    return {
      ...base,
      kind: "unknown",
      title: `API request failed (HTTP ${error.status})`,
      detail: error.detail ?? error.message,
      retryable: true,
    };
  }

  if (error instanceof TypeError) {
    return {
      kind: "network",
      title: "Unable to reach PIP API",
      detail:
        "Network connection to the local /api proxy failed. Check that the backend service is running.",
      retryable: true,
    };
  }

  if (error instanceof Error) {
    return {
      kind: "unknown",
      title: "Unexpected application error",
      detail: error.message || "An unexpected error occurred.",
      retryable: true,
    };
  }

  return {
    kind: "unknown",
    title: "Unexpected application error",
    detail: "An unknown error occurred while loading analytical data.",
    retryable: true,
  };
}
