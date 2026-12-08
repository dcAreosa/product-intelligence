import type { components } from "./generated/schema";

export type ApiErrorCode = components["schemas"]["ApiErrorResponse"]["code"];
export type ApiValidationErrorItem =
  components["schemas"]["ApiValidationErrorItem"];

export class ApiError extends Error {
  readonly status: number;
  readonly code?: ApiErrorCode | string;
  readonly detail?: string;
  readonly requestId?: string;
  readonly validationErrors?: ApiValidationErrorItem[];

  constructor(
    message: string,
    status: number,
    options?: {
      code?: string;
      detail?: string;
      requestId?: string;
      validationErrors?: ApiValidationErrorItem[];
    },
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = options?.code;
    this.detail = options?.detail;
    this.requestId = options?.requestId;
    this.validationErrors = options?.validationErrors;
  }
}

function normalizeValidationItems(raw: unknown): ApiValidationErrorItem[] {
  if (!Array.isArray(raw)) return [];
  const items: ApiValidationErrorItem[] = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== "object") continue;
    const obj = entry as Record<string, unknown>;
    const rawLoc = Array.isArray(obj.loc) ? obj.loc : [];
    const loc = rawLoc.map((part) => String(part));
    const messageRaw = obj.message ?? obj.msg;
    const message =
      typeof messageRaw === "string" ? messageRaw : "Validation error";
    const type = typeof obj.type === "string" ? obj.type : "value_error";
    items.push({ loc, message, type });
  }
  return items;
}

function summarizeValidationItems(items: ApiValidationErrorItem[]): string {
  return items
    .slice(0, 5)
    .map((item) => {
      const label = (item.loc ?? [])
        .filter(
          (part) => part !== "body" && part !== "query" && part !== "path",
        )
        .join(".");
      return label ? `${label}: ${item.message}` : item.message;
    })
    .join("; ");
}

async function buildApiError(
  path: string,
  response: Response,
): Promise<ApiError> {
  const baseMessage = `Request to ${path} failed with status ${response.status}`;
  const headerRequestId =
    response.headers && typeof response.headers.get === "function"
      ? (response.headers.get("X-Request-ID") ?? undefined)
      : undefined;

  let body: unknown = null;
  if (typeof response.json === "function") {
    try {
      body = await response.json();
    } catch {
      body = null;
    }
  }

  if (body && typeof body === "object") {
    const obj = body as Record<string, unknown>;
    const code = typeof obj.code === "string" ? obj.code : undefined;
    const requestId =
      typeof obj.request_id === "string" ? obj.request_id : headerRequestId;
    let validationErrors = normalizeValidationItems(obj.errors);
    let detail: string | undefined;

    if (typeof obj.detail === "string" && obj.detail.trim()) {
      detail = obj.detail.trim();
    } else if (Array.isArray(obj.detail)) {
      const rawFastApiItems = normalizeValidationItems(obj.detail);
      if (validationErrors.length === 0) {
        validationErrors = rawFastApiItems;
      }
      const summarized = summarizeValidationItems(rawFastApiItems);
      if (summarized) {
        detail = summarized;
      }
    }

    const message = detail ? `${baseMessage}: ${detail}` : baseMessage;
    return new ApiError(message, response.status, {
      code,
      detail,
      requestId,
      validationErrors:
        validationErrors.length > 0 ? validationErrors : undefined,
    });
  }

  return new ApiError(baseMessage, response.status, {
    requestId: headerRequestId,
  });
}

export type UnauthorizedListener = (path: string) => void;

const unauthorizedListeners = new Set<UnauthorizedListener>();
let currentAuthContextEpoch = 0;

/**
 * Advances the authorization-context epoch whenever the active principal,
 * scope fingerprint, or session boundary changes. Delayed HTTP 401 responses
 * started in an outgoing epoch are ignored so they cannot expire or disturb
 * a newly authenticated valid context.
 */
export function advanceAuthContextEpoch(): number {
  currentAuthContextEpoch += 1;
  return currentAuthContextEpoch;
}

/**
 * Subscribe to mid-session HTTP 401 responses from non-auth API endpoints.
 * HTTP 403 (resource-specific scope error) is intentionally NOT reported here.
 */
export function registerUnauthorizedListener(
  listener: UnauthorizedListener,
): () => void {
  unauthorizedListeners.add(listener);
  return () => {
    unauthorizedListeners.delete(listener);
  };
}

function notifyUnauthorizedIfNeeded(
  path: string,
  status: number,
  requestEpoch: number,
): void {
  if (status !== 401) return;
  if (path.startsWith("/api/v1/auth/")) return;
  if (requestEpoch !== currentAuthContextEpoch) return;
  for (const listener of unauthorizedListeners) {
    try {
      listener(path);
    } catch {
      // Keep API error propagation deterministic even if a listener throws.
    }
  }
}

export async function apiGet<T>(
  path: string,
  options?: {
    signal?: AbortSignal;
    acceptStatuses?: number[];
    cache?: RequestCache;
  },
): Promise<{ status: number; data: T }> {
  const requestEpoch = currentAuthContextEpoch;
  const response = await fetch(path, {
    method: "GET",
    headers: { Accept: "application/json" },
    signal: options?.signal,
    cache: options?.cache,
  });

  const accepted = options?.acceptStatuses ?? [];
  if (!response.ok && !accepted.includes(response.status)) {
    notifyUnauthorizedIfNeeded(path, response.status, requestEpoch);
    throw await buildApiError(path, response);
  }

  const data = (await response.json()) as T;
  return { status: response.status, data };
}

export async function apiPost<TResponse, TBody = unknown>(
  path: string,
  body: TBody,
  options?: {
    signal?: AbortSignal;
    acceptStatuses?: number[];
    headers?: Record<string, string>;
  },
): Promise<{ status: number; data: TResponse }> {
  const requestEpoch = currentAuthContextEpoch;
  const response = await fetch(path, {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...options?.headers,
    },
    body: JSON.stringify(body),
    signal: options?.signal,
  });

  const accepted = options?.acceptStatuses ?? [];
  if (!response.ok && !accepted.includes(response.status)) {
    notifyUnauthorizedIfNeeded(path, response.status, requestEpoch);
    throw await buildApiError(path, response);
  }

  const data = (await response.json()) as TResponse;
  return { status: response.status, data };
}
