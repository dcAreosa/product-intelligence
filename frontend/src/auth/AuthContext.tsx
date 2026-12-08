import { type QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  type AuthMeResponse,
  buildSafeLoginUrl,
  fetchAuthMe,
  postAuthLogout,
} from "../api/auth";
import {
  ApiError,
  advanceAuthContextEpoch,
  registerUnauthorizedListener,
} from "../api/client";
import { createPipQueryClient } from "../query/queryPolicies";
import { resetSyncInvalidationTracking } from "../query/useSyncQueries";
import {
  AUTH_BROADCAST_CHANNEL_NAME,
  AUTH_REVALIDATE_INTERVAL_MS,
  AUTH_STORAGE_EVENT_KEY,
  AuthContext,
  type AuthContextValue,
  type AuthLifecycleStatus,
} from "./authContextState";

interface CrossTabAuthEvent {
  type: "logout" | "auth-changed";
  ts: number;
  senderId?: string;
}

function computeAuthContextKey(me: AuthMeResponse): string {
  const principal = me.principal_id ?? "anonymous";
  const fingerprint = me.auth_context_fingerprint ?? "";
  return `${me.auth_mode}|${principal}|${fingerprint}`;
}

function broadcastCrossTabAuthEvent(
  type: CrossTabAuthEvent["type"],
  senderId: string,
): void {
  const payload: CrossTabAuthEvent = { type, ts: Date.now(), senderId };
  if (typeof BroadcastChannel !== "undefined") {
    try {
      const channel = new BroadcastChannel(AUTH_BROADCAST_CHANNEL_NAME);
      channel.postMessage(payload);
      channel.close();
    } catch {
      // Ignore BroadcastChannel unavailability in restricted browser contexts.
    }
  }
  if (typeof window !== "undefined" && window.localStorage) {
    try {
      window.localStorage.setItem(
        AUTH_STORAGE_EVENT_KEY,
        JSON.stringify(payload),
      );
    } catch {
      // Ignore storage quota or privacy-mode exceptions.
    }
  }
}

export interface AuthProviderProps {
  /**
   * Optional initial QueryClient (primarily for tests). Whenever the
   * authorization context changes, expires, or signs out, AuthProvider
   * cancels and clears the outgoing client and swaps in a brand-new
   * QueryClient instance so delayed responses cannot repopulate the new context.
   */
  initialQueryClient?: QueryClient;
  /**
   * Optional navigation handler for sign-in / end-session redirects (injectable in tests).
   */
  navigateExternal?: (url: string) => void;
  children: React.ReactNode;
}

export function AuthProvider({
  initialQueryClient,
  navigateExternal,
  children,
}: AuthProviderProps) {
  const [status, setStatus] = useState<AuthLifecycleStatus>("bootstrapping");
  const [me, setMe] = useState<AuthMeResponse | null>(null);
  const [errorDetail, setErrorDetail] = useState<string | null>(null);
  const [logoutError, setLogoutError] = useState<string | null>(null);

  const [queryClient, setQueryClient] = useState<QueryClient>(
    () => initialQueryClient ?? createPipQueryClient(),
  );
  const queryClientRef = useRef<QueryClient>(queryClient);
  queryClientRef.current = queryClient;

  const [authContextKey, setAuthContextKey] = useState<string>("bootstrapping");
  const authContextKeyRef = useRef<string>("bootstrapping");
  authContextKeyRef.current = authContextKey;

  const statusRef = useRef<AuthLifecycleStatus>(status);
  statusRef.current = status;

  const meRef = useRef<AuthMeResponse | null>(me);
  meRef.current = me;

  const requestSeqRef = useRef<number>(0);
  const epochRef = useRef<number>(0);
  const tabIdRef = useRef<string>(
    `tab-${Math.random().toString(36).slice(2)}-${Date.now()}`,
  );

  const teardownProtectedCaches = useCallback((nextKey: string) => {
    advanceAuthContextEpoch();
    const outgoing = queryClientRef.current;
    // Cancel all in-flight queries and clear cached commercial/operational data
    // on the outgoing client before swapping in a fresh QueryClient instance.
    void outgoing.cancelQueries();
    outgoing.clear();
    resetSyncInvalidationTracking();

    const freshClient = createPipQueryClient();
    queryClientRef.current = freshClient;
    setQueryClient(freshClient);

    authContextKeyRef.current = nextKey;
    setAuthContextKey(nextKey);
  }, []);

  const revalidate = useCallback(
    async (options?: { fromUnauthorizedResponse?: boolean }) => {
      if (statusRef.current === "signing_out") {
        return;
      }
      const seq = ++requestSeqRef.current;
      const wasAdmitted = statusRef.current === "admitted";
      const prevContextKey = authContextKeyRef.current;

      try {
        const nextMe = await fetchAuthMe();
        // Discard stale/out-of-order responses (including if signOut() started).
        if (seq !== requestSeqRef.current) {
          return;
        }

        setErrorDetail(null);
        setLogoutError(null);

        if (!nextMe.authenticated) {
          epochRef.current += 1;
          const nextKey = `unauthenticated:${epochRef.current}`;
          if (wasAdmitted || options?.fromUnauthorizedResponse) {
            teardownProtectedCaches(nextKey);
            setMe(nextMe);
            setStatus("session_expired");
          } else {
            if (prevContextKey !== nextKey) {
              teardownProtectedCaches(nextKey);
            }
            setMe(nextMe);
            setStatus("unauthenticated");
          }
          return;
        }

        if (!nextMe.admitted) {
          epochRef.current += 1;
          const nextKey = `unassigned:${epochRef.current}`;
          if (wasAdmitted || prevContextKey !== nextKey) {
            teardownProtectedCaches(nextKey);
          }
          setMe(nextMe);
          setStatus("unassigned");
          return;
        }

        const nextContextKey = computeAuthContextKey(nextMe);
        if (wasAdmitted && prevContextKey !== nextContextKey) {
          // Principal or authorization context (scopes/capabilities) changed:
          // isolate caches and replace QueryClient immediately.
          teardownProtectedCaches(nextContextKey);
        } else if (!wasAdmitted) {
          advanceAuthContextEpoch();
          authContextKeyRef.current = nextContextKey;
          setAuthContextKey(nextContextKey);
        }
        setMe(nextMe);
        setStatus("admitted");
      } catch (err) {
        if (seq !== requestSeqRef.current) {
          return;
        }

        if (err instanceof ApiError && err.status === 401) {
          epochRef.current += 1;
          const nextKey = `unauthenticated:${epochRef.current}`;
          teardownProtectedCaches(nextKey);
          setMe(null);
          setErrorDetail(null);
          setStatus(
            wasAdmitted || options?.fromUnauthorizedResponse
              ? "session_expired"
              : "unauthenticated",
          );
          return;
        }

        const detail =
          err instanceof ApiError
            ? (err.detail ?? err.message)
            : err instanceof Error
              ? err.message
              : "Unable to verify authentication status.";

        // If already admitted and a transient background refresh fails with a
        // network/5xx error (not 401), do not wipe active work unless this was
        // triggered by a 401 or initial bootstrap.
        if (wasAdmitted && !options?.fromUnauthorizedResponse) {
          return;
        }

        if (wasAdmitted) {
          epochRef.current += 1;
          teardownProtectedCaches(`unavailable:${epochRef.current}`);
        }
        setErrorDetail(detail);
        setStatus("service_unavailable");
      }
    },
    [teardownProtectedCaches],
  );

  // Initial auth bootstrap on mount
  useEffect(() => {
    void revalidate();
  }, [revalidate]);

  // Global mid-session 401 handler (ignores 403 resource-specific scope errors)
  useEffect(() => {
    return registerUnauthorizedListener(() => {
      if (statusRef.current === "admitted") {
        void revalidate({ fromUnauthorizedResponse: true });
      }
    });
  }, [revalidate]);

  // Focus, online reconnect, visibility change, and 60s visible-tab revalidation
  useEffect(() => {
    if (typeof window === "undefined") return;

    const handleFocus = () => {
      if (
        statusRef.current === "admitted" ||
        statusRef.current === "unassigned" ||
        statusRef.current === "service_unavailable"
      ) {
        void revalidate();
      }
    };

    const handleOnline = () => {
      if (statusRef.current !== "signing_out") {
        void revalidate();
      }
    };

    const handleVisibilityChange = () => {
      if (
        typeof document !== "undefined" &&
        document.visibilityState === "visible" &&
        statusRef.current === "admitted"
      ) {
        void revalidate();
      }
    };

    window.addEventListener("focus", handleFocus);
    window.addEventListener("online", handleOnline);
    document.addEventListener("visibilitychange", handleVisibilityChange);

    const intervalId = window.setInterval(() => {
      if (
        statusRef.current === "admitted" &&
        (typeof document === "undefined" ||
          document.visibilityState === "visible")
      ) {
        void revalidate();
      }
    }, AUTH_REVALIDATE_INTERVAL_MS);

    return () => {
      window.removeEventListener("focus", handleFocus);
      window.removeEventListener("online", handleOnline);
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      window.clearInterval(intervalId);
    };
  }, [revalidate]);

  // Cross-tab non-sensitive logout/auth-change notifications
  useEffect(() => {
    if (typeof window === "undefined") return;

    const handleCrossTabEvent = (event: CrossTabAuthEvent) => {
      if (!event || typeof event.type !== "string") return;
      if (event.senderId && event.senderId === tabIdRef.current) return;
      if (event.type === "logout") {
        requestSeqRef.current += 1;
        epochRef.current += 1;
        teardownProtectedCaches(`unauthenticated:${epochRef.current}`);
        setMe(null);
        setErrorDetail(null);
        setLogoutError(null);
        setStatus("unauthenticated");
      } else if (event.type === "auth-changed") {
        void revalidate();
      }
    };

    let channel: BroadcastChannel | null = null;
    if (typeof BroadcastChannel !== "undefined") {
      try {
        channel = new BroadcastChannel(AUTH_BROADCAST_CHANNEL_NAME);
        channel.onmessage = (msg: MessageEvent<CrossTabAuthEvent>) => {
          handleCrossTabEvent(msg.data);
        };
      } catch {
        channel = null;
      }
    }

    const handleStorage = (event: StorageEvent) => {
      if (event.key !== AUTH_STORAGE_EVENT_KEY || !event.newValue) return;
      try {
        const parsed = JSON.parse(event.newValue) as CrossTabAuthEvent;
        handleCrossTabEvent(parsed);
      } catch {
        // Ignore malformed storage events.
      }
    };

    window.addEventListener("storage", handleStorage);
    return () => {
      window.removeEventListener("storage", handleStorage);
      if (channel) {
        channel.close();
      }
    };
  }, [revalidate, teardownProtectedCaches]);

  const signIn = useCallback(
    (returnPath?: string) => {
      const targetNext =
        returnPath ??
        (typeof window !== "undefined"
          ? `${window.location.pathname}${window.location.search}`
          : "/products");
      const url = buildSafeLoginUrl(targetNext, meRef.current?.login_url);
      if (navigateExternal) {
        navigateExternal(url);
      } else if (typeof window !== "undefined") {
        window.location.assign(url);
      }
    },
    [navigateExternal],
  );

  const signOut = useCallback(async () => {
    // Invalidate any in-flight /api/v1/auth/me responses immediately.
    requestSeqRef.current += 1;
    epochRef.current += 1;

    // Close protected boundary and tear down caches BEFORE the network call.
    setStatus("signing_out");
    setMe(null);
    setErrorDetail(null);
    setLogoutError(null);
    teardownProtectedCaches(`signed-out:${epochRef.current}`);
    broadcastCrossTabAuthEvent("logout", tabIdRef.current);

    try {
      const response = await postAuthLogout();
      setStatus("unauthenticated");
      if (
        response.end_session_url &&
        response.end_session_url.startsWith("https://")
      ) {
        if (navigateExternal) {
          navigateExternal(response.end_session_url);
        } else if (typeof window !== "undefined") {
          window.location.assign(response.end_session_url);
        }
      }
    } catch (err) {
      const detail =
        err instanceof ApiError
          ? (err.detail ?? err.message)
          : err instanceof Error
            ? err.message
            : "Sign-out could not be confirmed by the server.";
      setLogoutError(detail);
      setStatus("unauthenticated");
    }
  }, [navigateExternal, teardownProtectedCaches]);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      me,
      authContextKey,
      errorDetail,
      logoutError,
      revalidate,
      signIn,
      signOut,
    }),
    [
      status,
      me,
      authContextKey,
      errorDetail,
      logoutError,
      revalidate,
      signIn,
      signOut,
    ],
  );

  return (
    <AuthContext.Provider value={value}>
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    </AuthContext.Provider>
  );
}
