import { apiGet, apiPost } from "./client";
import type { components } from "./generated/schema";

export type AuthMeResponse = components["schemas"]["AuthMeResponse"];
export type AuthLogoutResponse = components["schemas"]["AuthLogoutResponse"];

export const AUTH_CSRF_HEADER = "X-PIP-Auth-Request";
export const DEFAULT_LOGIN_URL = "/api/v1/auth/login";
export const DEFAULT_RETURN_PATH = "/products";

const SCHEME_PREFIX_PATTERN = /^[a-zA-Z][a-zA-Z0-9+.-]*:/;

function hasControlChars(value: string): boolean {
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i);
    if (code <= 0x1f || code === 0x7f) {
      return true;
    }
  }
  return false;
}

/**
 * Validates and normalizes a relative same-origin return path for OIDC login.
 * Rejects protocol-relative URLs, backslashes, schemes, control characters,
 * encoded slash/backslash bypasses, API paths, and /access-denied loops.
 */
export function sanitizeReturnPath(rawPath: string | null | undefined): string {
  if (!rawPath || typeof rawPath !== "string") {
    return DEFAULT_RETURN_PATH;
  }
  const trimmed = rawPath.trim();
  if (!trimmed.startsWith("/")) {
    return DEFAULT_RETURN_PATH;
  }
  if (
    trimmed.startsWith("//") ||
    trimmed.startsWith("/\\") ||
    trimmed.includes("\\") ||
    hasControlChars(trimmed) ||
    SCHEME_PREFIX_PATTERN.test(trimmed)
  ) {
    return DEFAULT_RETURN_PATH;
  }

  let decoded = trimmed;
  try {
    decoded = decodeURIComponent(trimmed);
  } catch {
    return DEFAULT_RETURN_PATH;
  }
  if (
    decoded.startsWith("//") ||
    decoded.startsWith("/\\") ||
    decoded.includes("\\") ||
    hasControlChars(decoded)
  ) {
    return DEFAULT_RETURN_PATH;
  }

  try {
    const parsed = new URL(trimmed, "https://pip.local");
    if (parsed.origin !== "https://pip.local") {
      return DEFAULT_RETURN_PATH;
    }
    const pathname = parsed.pathname;
    if (
      !pathname.startsWith("/") ||
      pathname.startsWith("//") ||
      pathname.startsWith("/api/") ||
      pathname === "/api" ||
      pathname === "/access-denied"
    ) {
      return DEFAULT_RETURN_PATH;
    }
    return `${pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return DEFAULT_RETURN_PATH;
  }
}

/**
 * Builds a safe same-origin backend OIDC login navigation URL preserving
 * only a validated relative return path.
 */
export function buildSafeLoginUrl(
  rawNext: string | null | undefined,
  loginUrl?: string | null,
): string {
  const safeNext = sanitizeReturnPath(rawNext);
  let base = DEFAULT_LOGIN_URL;
  if (
    loginUrl &&
    typeof loginUrl === "string" &&
    loginUrl.startsWith("/") &&
    !loginUrl.startsWith("//") &&
    !loginUrl.includes("\\") &&
    !hasControlChars(loginUrl)
  ) {
    base = loginUrl;
  }
  const separator = base.includes("?") ? "&" : "?";
  return `${base}${separator}next=${encodeURIComponent(safeNext)}`;
}

export async function fetchAuthMe(
  signal?: AbortSignal,
): Promise<AuthMeResponse> {
  const { data } = await apiGet<AuthMeResponse>("/api/v1/auth/me", {
    signal,
    cache: "no-store",
  });
  return data;
}

export async function postAuthLogout(
  signal?: AbortSignal,
): Promise<AuthLogoutResponse> {
  const { data } = await apiPost<AuthLogoutResponse, Record<string, never>>(
    "/api/v1/auth/logout",
    {},
    {
      signal,
      headers: {
        [AUTH_CSRF_HEADER]: "1",
      },
    },
  );
  return data;
}
