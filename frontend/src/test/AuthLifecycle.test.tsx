import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppShellProviders } from "../App";
import {
  AUTH_CSRF_HEADER,
  type AuthMeResponse,
  buildSafeLoginUrl,
  sanitizeReturnPath,
} from "../api/auth";
import { apiGet, apiPost } from "../api/client";
import {
  AUTH_BROADCAST_CHANNEL_NAME,
  AUTH_STORAGE_EVENT_KEY,
  useAuth,
} from "../auth/authContextState";
import { AuthGate } from "../components/auth/AuthBoundaryScreens";
import { PipRoutes } from "../routing/appRoutes";
import {
  BEARER_TOKEN_AUTH_ME,
  LOCAL_DEV_AUTH_ME,
  OIDC_ANALYST_ME,
  OIDC_OPERATOR_ME,
  OIDC_UNASSIGNED_ME,
  OIDC_UNAUTHENTICATED_ME,
} from "./authFixtures";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json",
      "X-Request-ID": `req-auth-${status}`,
    },
  });
}

const CONTEXT_PAYLOAD = {
  sources: [
    {
      code: "zoca_woocommerce",
      name: "Zoca Store",
      source_type: "woocommerce",
      product_count: 14,
      last_import_at: "2026-11-20T08:30:00Z",
    },
  ],
  gsc_properties: [],
  ga4_properties: [],
  ads_accounts: [],
  categories: [],
  category_options: [],
};

const EMPTY_PRODUCTS_PAYLOAD = {
  items: [],
  total: 0,
  page: 1,
  page_size: 25,
  total_pages: 0,
  source_code: "zoca_woocommerce",
  date_from: "2026-10-01",
  date_to: "2026-10-31",
};

function createDeferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("Safe return-path validation and login URL construction", () => {
  it("preserves valid relative paths with analytical query parameters", () => {
    expect(
      sanitizeReturnPath(
        "/products?store=zoca_woocommerce&date_from=2026-10-01&date_to=2026-10-31",
      ),
    ).toBe(
      "/products?store=zoca_woocommerce&date_from=2026-10-01&date_to=2026-10-31",
    );
    expect(
      buildSafeLoginUrl(
        "/compare?store=zoca_woocommerce",
        "/api/v1/auth/login",
      ),
    ).toBe("/api/v1/auth/login?next=%2Fcompare%3Fstore%3Dzoca_woocommerce");
  });

  it("rejects open-redirect vectors, schemes, encoded slashes, API paths, and /access-denied", () => {
    const unsafe = [
      "//evil.example/steal",
      "https://evil.example/products",
      "http://evil.example",
      "/\\evil.example",
      "%2f%2fevil.example",
      "/%2f/evil.example",
      "javascript:alert(1)",
      "/api/v1/auth/logout",
      "/access-denied",
      "/products\r\nSet-Cookie: a=1",
    ];
    for (const candidate of unsafe) {
      expect(sanitizeReturnPath(candidate)).toBe("/products");
    }
    expect(buildSafeLoginUrl("//evil.example", "//evil.example/login")).toBe(
      "/api/v1/auth/login?next=%2Fproducts",
    );
  });
});

describe("Phase 4B.3 frontend authentication lifecycle", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("blocks all protected requests before admission and renders generic Sign-In screen with preserved return path", async () => {
    const requestedUrls: string[] = [];
    const navigatedTo: string[] = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      requestedUrls.push(url);
      if (url.startsWith("/api/v1/auth/me")) {
        return jsonResponse(OIDC_UNAUTHENTICATED_ME);
      }
      return jsonResponse({ detail: "Should not be called" }, 500);
    });

    render(
      <AppShellProviders navigateExternal={(url) => navigatedTo.push(url)}>
        <MemoryRouter
          initialEntries={[
            "/products?store=zoca_woocommerce&date_from=2026-10-01",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    expect(
      await screen.findByRole("heading", { name: /sign in to continue/i }),
    ).toBeInTheDocument();

    // No password inputs and no hardcoded Microsoft branding
    expect(document.querySelector('input[type="password"]')).toBeNull();
    expect(screen.queryByText(/microsoft/i)).not.toBeInTheDocument();

    // Strictly only /api/v1/auth/me was called — zero protected or sync polling requests
    expect(requestedUrls).toEqual(["/api/v1/auth/me"]);

    fireEvent.click(
      screen.getByRole("button", {
        name: /sign in with organization account/i,
      }),
    );
    expect(navigatedTo).toEqual([
      "/api/v1/auth/login?next=%2Fproducts%3Fstore%3Dzoca_woocommerce%26date_from%3D2026-10-01",
    ]);
  });

  it("renders Access-Not-Assigned screen for authenticated unassigned users with zero commercial queries", async () => {
    const requestedUrls: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      requestedUrls.push(url);
      if (url.startsWith("/api/v1/auth/me")) {
        return jsonResponse(OIDC_UNASSIGNED_ME);
      }
      return jsonResponse({ detail: "Should not be called" }, 500);
    });

    render(
      <AppShellProviders>
        <MemoryRouter initialEntries={["/access-denied"]}>
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    expect(
      await screen.findByRole("heading", { name: /access not assigned/i }),
    ).toBeInTheDocument();
    expect(screen.getByText("New Colleague")).toBeInTheDocument();
    expect(screen.getByText("new.colleague@example.com")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /sign out/i }),
    ).toBeInTheDocument();
    expect(requestedUrls).toEqual(["/api/v1/auth/me"]);
  });

  it("renders service-unavailable state when /api/v1/auth/me fails and recovers on Retry", async () => {
    let attempt = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.startsWith("/api/v1/auth/me")) {
        attempt += 1;
        if (attempt === 1) {
          return jsonResponse({ detail: "Backend starting up" }, 503);
        }
        return jsonResponse(OIDC_UNAUTHENTICATED_ME);
      }
      return jsonResponse({ detail: "Not mocked" }, 404);
    });

    render(
      <AppShellProviders>
        <MemoryRouter initialEntries={["/products"]}>
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    expect(
      await screen.findByRole("heading", {
        name: /authentication service unavailable/i,
      }),
    ).toBeInTheDocument();
    expect(screen.getByText(/backend starting up/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^retry$/i }));
    expect(
      await screen.findByRole("heading", { name: /sign in to continue/i }),
    ).toBeInTheDocument();
  });

  it("preserves local_dev and bearer_token parity without login screen or Sign-Out button", async () => {
    for (const authMe of [LOCAL_DEV_AUTH_ME, BEARER_TOKEN_AUTH_ME]) {
      vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.startsWith("/api/v1/auth/me")) return jsonResponse(authMe);
        if (url.startsWith("/api/v1/health/live")) {
          return jsonResponse({ status: "ok" });
        }
        if (url.startsWith("/api/v1/health/ready")) {
          return jsonResponse({ status: "ok", database: "ok" });
        }
        if (url.startsWith("/api/v1/intelligence/context")) {
          return jsonResponse(CONTEXT_PAYLOAD);
        }
        if (url.startsWith("/api/v1/intelligence/products")) {
          return jsonResponse(EMPTY_PRODUCTS_PAYLOAD);
        }
        if (url.startsWith("/api/v1/sync/status")) {
          return jsonResponse({
            can_trigger_sync: authMe.can_trigger_sync,
            datasets: [],
            worker: { status: "idle" },
          });
        }
        return jsonResponse({}, 404);
      });

      const { unmount } = render(
        <AppShellProviders>
          <MemoryRouter initialEntries={["/products"]}>
            <PipRoutes />
          </MemoryRouter>
        </AppShellProviders>,
      );

      expect(
        await screen.findByRole("heading", {
          name: /product intelligence platform/i,
        }),
      ).toBeInTheDocument();
      expect(
        screen.queryByRole("button", { name: /sign out/i }),
      ).not.toBeInTheDocument();
      unmount();
      vi.restoreAllMocks();
    }
  });

  it("shows Analyst vs Operator role badge and Sign-Out button in oidc_session mode, and sends CSRF header on logout", async () => {
    let logoutHeaders: HeadersInit | undefined;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.startsWith("/api/v1/auth/me")) {
        return jsonResponse(OIDC_OPERATOR_ME);
      }
      if (url.startsWith("/api/v1/auth/logout")) {
        logoutHeaders = init?.headers;
        return jsonResponse({ logged_out: true, end_session_url: null });
      }
      if (url.startsWith("/api/v1/health/live")) {
        return jsonResponse({ status: "ok" });
      }
      if (url.startsWith("/api/v1/health/ready")) {
        return jsonResponse({ status: "ok", database: "ok" });
      }
      if (url.startsWith("/api/v1/intelligence/context")) {
        return jsonResponse(CONTEXT_PAYLOAD);
      }
      if (url.startsWith("/api/v1/intelligence/products")) {
        return jsonResponse(EMPTY_PRODUCTS_PAYLOAD);
      }
      if (url.startsWith("/api/v1/sync/status")) {
        return jsonResponse({
          can_trigger_sync: true,
          datasets: [],
          worker: { status: "idle" },
        });
      }
      return jsonResponse({}, 404);
    });

    render(
      <AppShellProviders>
        <MemoryRouter initialEntries={["/products"]}>
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    expect(await screen.findByText("Carlos Operator")).toBeInTheDocument();
    expect(screen.getByText("Operator")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /sign out/i }));

    expect(
      await screen.findByRole("heading", { name: /sign in to continue/i }),
    ).toBeInTheDocument();
    expect((logoutHeaders as Record<string, string>)?.[AUTH_CSRF_HEADER]).toBe(
      "1",
    );
  });

  it("does not claim logout succeeded when POST /api/v1/auth/logout fails, while closing protected boundary", async () => {
    let logoutAttempts = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.startsWith("/api/v1/auth/me")) {
        return jsonResponse(OIDC_ANALYST_ME);
      }
      if (url.startsWith("/api/v1/auth/logout")) {
        logoutAttempts += 1;
        if (logoutAttempts === 1) {
          return jsonResponse({ detail: "Session store timeout" }, 503);
        }
        return jsonResponse({ logged_out: true, end_session_url: null });
      }
      if (url.startsWith("/api/v1/health/live")) {
        return jsonResponse({ status: "ok" });
      }
      if (url.startsWith("/api/v1/health/ready")) {
        return jsonResponse({ status: "ok", database: "ok" });
      }
      if (url.startsWith("/api/v1/intelligence/context")) {
        return jsonResponse(CONTEXT_PAYLOAD);
      }
      if (url.startsWith("/api/v1/intelligence/products")) {
        return jsonResponse(EMPTY_PRODUCTS_PAYLOAD);
      }
      if (url.startsWith("/api/v1/sync/status")) {
        return jsonResponse({
          can_trigger_sync: false,
          datasets: [],
          worker: { status: "idle" },
        });
      }
      return jsonResponse({}, 404);
    });

    render(
      <AppShellProviders>
        <MemoryRouter initialEntries={["/products"]}>
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    expect(await screen.findByText("Elena Analyst")).toBeInTheDocument();
    expect(screen.getByText("Analyst")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /sign out/i }));

    expect(
      await screen.findByRole("heading", {
        name: /sign-out could not be confirmed/i,
      }),
    ).toBeInTheDocument();
    expect(screen.getByText(/session store timeout/i)).toBeInTheDocument();
    expect(screen.queryByText("Elena Analyst")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /retry sign out/i }));
    expect(
      await screen.findByRole("heading", { name: /sign in to continue/i }),
    ).toBeInTheDocument();
    expect(logoutAttempts).toBe(2);
  });

  it("transitions to session_expired on mid-session 401 but NOT on resource-specific 403", async () => {
    let authState: AuthMeResponse = OIDC_ANALYST_ME;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.startsWith("/api/v1/auth/me")) {
        return jsonResponse(authState);
      }
      if (url.startsWith("/api/v1/protected/forbidden")) {
        return jsonResponse({ detail: "Source scope denied" }, 403);
      }
      if (url.startsWith("/api/v1/protected/expired")) {
        authState = OIDC_UNAUTHENTICATED_ME;
        return jsonResponse({ detail: "Session expired" }, 401);
      }
      return jsonResponse({}, 404);
    });

    function Probe() {
      const trigger403 = () => {
        void apiGet("/api/v1/protected/forbidden").catch(() => undefined);
      };
      const trigger401 = () => {
        void apiGet("/api/v1/protected/expired").catch(() => undefined);
      };
      return (
        <div>
          <p>Protected Workspace Active</p>
          <button type="button" onClick={trigger403}>
            Trigger 403
          </button>
          <button type="button" onClick={trigger401}>
            Trigger 401
          </button>
        </div>
      );
    }

    render(
      <AppShellProviders>
        <MemoryRouter initialEntries={["/products?store=zoca_woocommerce"]}>
          <AuthGate>
            <Probe />
          </AuthGate>
        </MemoryRouter>
      </AppShellProviders>,
    );

    expect(
      await screen.findByText("Protected Workspace Active"),
    ).toBeInTheDocument();

    // 403 must NOT log the user out
    fireEvent.click(screen.getByRole("button", { name: "Trigger 403" }));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 30));
    });
    expect(screen.getByText("Protected Workspace Active")).toBeInTheDocument();

    // Mid-session 401 revalidates /api/v1/auth/me and transitions to session_expired
    fireEvent.click(screen.getByRole("button", { name: "Trigger 401" }));
    expect(
      await screen.findByRole("heading", {
        name: /your session has expired/i,
      }),
    ).toBeInTheDocument();
  });

  it("isolates QueryClient on principal switch and same-principal auth_context_fingerprint reduction, preventing delayed previous-user responses from repopulating cache", async () => {
    let currentAuthMe: AuthMeResponse = OIDC_OPERATOR_ME;
    const delayedUserAResponse = createDeferred<Response>();
    let fetchCount = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.startsWith("/api/v1/auth/me")) {
        return jsonResponse(currentAuthMe);
      }
      if (url.startsWith("/api/v1/intelligence/secret")) {
        fetchCount += 1;
        if (fetchCount === 1) {
          return delayedUserAResponse.promise;
        }
        return jsonResponse({ secret: "UserB-Scoped-Data" });
      }
      return jsonResponse({}, 404);
    });

    const observedClients = new Set<unknown>();

    function CacheProbe() {
      const qc = useQueryClient();
      const { me, revalidate } = useAuth();
      observedClients.add(qc);
      const q = useQuery({
        queryKey: ["secret-probe"],
        queryFn: async () => {
          const { data } = await apiGet<{ secret: string }>(
            "/api/v1/intelligence/secret",
          );
          return data;
        },
        retry: false,
      });
      return (
        <div>
          <p data-testid="principal">{me?.principal_id}</p>
          <p data-testid="fingerprint">{me?.auth_context_fingerprint}</p>
          <p data-testid="secret">{q.data?.secret ?? "loading"}</p>
          <button type="button" onClick={() => void revalidate()}>
            Revalidate
          </button>
        </div>
      );
    }

    render(
      <AppShellProviders>
        <MemoryRouter initialEntries={["/products"]}>
          <AuthGate>
            <CacheProbe />
          </AuthGate>
        </MemoryRouter>
      </AppShellProviders>,
    );

    expect(await screen.findByTestId("principal")).toHaveTextContent(
      OIDC_OPERATOR_ME.principal_id ?? "",
    );
    expect(screen.getByTestId("secret")).toHaveTextContent("loading");

    // 1. Same principal, reduced scopes (auth_context_fingerprint changes)
    currentAuthMe = {
      ...OIDC_OPERATOR_ME,
      access_level: "analyst",
      can_trigger_sync: false,
      auth_context_fingerprint: "fp-carlos-reduced-v2",
    };
    fireEvent.click(screen.getByRole("button", { name: "Revalidate" }));

    await waitFor(() => {
      expect(screen.getByTestId("fingerprint")).toHaveTextContent(
        "fp-carlos-reduced-v2",
      );
    });
    expect(observedClients.size).toBe(2);

    // Delayed response from previous authorization context resolves now — MUST NOT overwrite new context!
    await act(async () => {
      delayedUserAResponse.resolve(
        jsonResponse({ secret: "STALE-USER-A-LEAK" }),
      );
      await Promise.resolve();
    });

    await waitFor(() => {
      expect(screen.getByTestId("secret")).toHaveTextContent(
        "UserB-Scoped-Data",
      );
    });
    expect(screen.queryByText("STALE-USER-A-LEAK")).not.toBeInTheDocument();

    // 2. Principal identity switch replaces QueryClient again
    currentAuthMe = OIDC_ANALYST_ME;
    fireEvent.click(screen.getByRole("button", { name: "Revalidate" }));
    await waitFor(() => {
      expect(screen.getByTestId("principal")).toHaveTextContent(
        OIDC_ANALYST_ME.principal_id ?? "",
      );
    });
    expect(observedClients.size).toBe(3);
  });

  it("ignores older overlapping /api/v1/auth/me responses (monotonic sequence guard)", async () => {
    const firstAuth = createDeferred<Response>();
    const secondAuth = createDeferred<Response>();
    let call = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.startsWith("/api/v1/auth/me")) {
        call += 1;
        if (call === 1) return firstAuth.promise;
        return secondAuth.promise;
      }
      return jsonResponse({}, 404);
    });

    render(
      <AppShellProviders>
        <MemoryRouter initialEntries={["/products"]}>
          <AuthGate>
            <p>Admitted Content</p>
          </AuthGate>
        </MemoryRouter>
      </AppShellProviders>,
    );

    expect(
      screen.getByRole("heading", { name: /verifying session/i }),
    ).toBeInTheDocument();

    // Trigger a newer revalidation via window online event before first resolves
    await act(async () => {
      window.dispatchEvent(new Event("online"));
    });

    // Newer response resolves FIRST as unauthenticated
    await act(async () => {
      secondAuth.resolve(jsonResponse(OIDC_UNAUTHENTICATED_ME));
      await Promise.resolve();
    });
    expect(
      await screen.findByRole("heading", { name: /sign in to continue/i }),
    ).toBeInTheDocument();

    // Older response resolves LATER as admitted — MUST be discarded!
    await act(async () => {
      firstAuth.resolve(jsonResponse(OIDC_OPERATOR_ME));
      await Promise.resolve();
    });
    expect(screen.queryByText("Admitted Content")).not.toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: /sign in to continue/i }),
    ).toBeInTheDocument();
  });

  it("handles cross-tab logout notifications via storage/BroadcastChannel without storing sensitive data", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.startsWith("/api/v1/auth/me")) {
        return jsonResponse(OIDC_ANALYST_ME);
      }
      return jsonResponse({}, 404);
    });

    render(
      <AppShellProviders>
        <MemoryRouter initialEntries={["/products"]}>
          <AuthGate>
            <p>Tab Protected Workspace</p>
          </AuthGate>
        </MemoryRouter>
      </AppShellProviders>,
    );

    expect(
      await screen.findByText("Tab Protected Workspace"),
    ).toBeInTheDocument();

    // Simulate logout event broadcast from another tab
    await act(async () => {
      if (typeof BroadcastChannel !== "undefined") {
        const ch = new BroadcastChannel(AUTH_BROADCAST_CHANNEL_NAME);
        ch.postMessage({ type: "logout", ts: Date.now() });
        ch.close();
      } else {
        window.dispatchEvent(
          new StorageEvent("storage", {
            key: AUTH_STORAGE_EVENT_KEY,
            newValue: JSON.stringify({ type: "logout", ts: Date.now() }),
          }),
        );
      }
    });

    expect(
      await screen.findByRole("heading", { name: /sign in to continue/i }),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("Tab Protected Workspace"),
    ).not.toBeInTheDocument();

    // Ensure no credentials, tokens, or PII were stored in localStorage
    const serializedStorage = JSON.stringify(window.localStorage);
    expect(serializedStorage).not.toContain("elena@example.com");
    expect(serializedStorage).not.toContain("entra:");
  });

  it("ignores delayed HTTP 401 from an outgoing authorization context and prevents stale mutation callbacks from affecting replacement QueryClient", async () => {
    let currentAuthMe: AuthMeResponse = OIDC_OPERATOR_ME;
    let authMeCalls = 0;
    const delayed401 = createDeferred<Response>();
    const delayedMutation = createDeferred<Response>();

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.startsWith("/api/v1/auth/me")) {
        authMeCalls += 1;
        return jsonResponse(currentAuthMe);
      }
      if (url.startsWith("/api/v1/protected/slow-401")) {
        return delayed401.promise;
      }
      if (url.startsWith("/api/v1/sync/trigger")) {
        return delayedMutation.promise;
      }
      return jsonResponse({}, 404);
    });

    const clients: Array<{
      id: string;
      qc: ReturnType<typeof useQueryClient>;
    }> = [];

    function IsolationProbe() {
      const qc = useQueryClient();
      const { me, revalidate } = useAuth();
      const id = me?.principal_id ?? "none";
      if (!clients.some((c) => c.qc === qc)) {
        clients.push({ id, qc });
      }
      const mutation = useMutation({
        mutationFn: async () => apiPost("/api/v1/sync/trigger", {}),
        onSuccess: () => {
          qc.setQueryData(["mutation-marker"], `mutated-by-${id}`);
        },
      });
      return (
        <div>
          <p data-testid="active-principal">{id}</p>
          <button
            type="button"
            onClick={() => {
              void apiGet("/api/v1/protected/slow-401").catch(() => undefined);
            }}
          >
            Start Slow 401
          </button>
          <button type="button" onClick={() => mutation.mutate()}>
            Start Slow Mutation
          </button>
          <button type="button" onClick={() => void revalidate()}>
            Switch Context
          </button>
        </div>
      );
    }

    render(
      <AppShellProviders>
        <MemoryRouter initialEntries={["/products"]}>
          <AuthGate>
            <IsolationProbe />
          </AuthGate>
        </MemoryRouter>
      </AppShellProviders>,
    );

    expect(await screen.findByTestId("active-principal")).toHaveTextContent(
      OIDC_OPERATOR_ME.principal_id ?? "",
    );

    // Start both a slow request (that will return 401) and a slow mutation under Operator
    fireEvent.click(screen.getByRole("button", { name: "Start Slow 401" }));
    fireEvent.click(
      screen.getByRole("button", { name: "Start Slow Mutation" }),
    );

    // Switch to Analyst before either settles
    currentAuthMe = OIDC_ANALYST_ME;
    fireEvent.click(screen.getByRole("button", { name: "Switch Context" }));
    await waitFor(() => {
      expect(screen.getByTestId("active-principal")).toHaveTextContent(
        OIDC_ANALYST_ME.principal_id ?? "",
      );
    });
    expect(clients.length).toBe(2);
    const replacementQc = clients[1]?.qc;
    expect(replacementQc).toBeDefined();
    const callsBeforeDelayed401 = authMeCalls;

    // Now the outgoing Operator's delayed 401 and delayed mutation settle!
    await act(async () => {
      delayed401.resolve(jsonResponse({ detail: "Old session expired" }, 401));
      delayedMutation.resolve(jsonResponse({ accepted: true }, 202));
      await new Promise((r) => setTimeout(r, 30));
    });

    // Replacement Analyst context MUST remain admitted, no spurious /auth/me revalidation,
    // and replacement QueryClient MUST NOT receive the outgoing mutation's write!
    expect(screen.getByTestId("active-principal")).toHaveTextContent(
      OIDC_ANALYST_ME.principal_id ?? "",
    );
    expect(authMeCalls).toBe(callsBeforeDelayed401);
    expect(replacementQc?.getQueryData(["mutation-marker"])).toBeUndefined();
  });

  it("reconciles previously selected unauthorized store on principal switch while preserving unrelated filters and reporting dates", async () => {
    let currentAuthMe: AuthMeResponse = {
      ...OIDC_OPERATOR_ME,
      allowed_source_codes: ["store_a", "store_b"],
      auth_context_fingerprint: "fp-ab",
    };

    const storeBProductRequests: string[] = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.startsWith("/api/v1/auth/me")) {
        return jsonResponse(currentAuthMe);
      }
      if (url.startsWith("/api/v1/health/live")) {
        return jsonResponse({ status: "ok" });
      }
      if (url.startsWith("/api/v1/health/ready")) {
        return jsonResponse({ status: "ok", database: "ok" });
      }
      if (url.startsWith("/api/v1/intelligence/context")) {
        const sources = currentAuthMe.allowed_source_codes?.includes("store_b")
          ? [
              {
                code: "store_a",
                name: "Store A",
                source_type: "woocommerce",
                product_count: 10,
                last_import_at: "2026-11-20T08:30:00Z",
              },
              {
                code: "store_b",
                name: "Store B",
                source_type: "woocommerce",
                product_count: 20,
                last_import_at: "2026-11-20T08:30:00Z",
              },
            ]
          : [
              {
                code: "store_a",
                name: "Store A",
                source_type: "woocommerce",
                product_count: 10,
                last_import_at: "2026-11-20T08:30:00Z",
              },
            ];
        return jsonResponse({
          sources,
          gsc_properties: [],
          ga4_properties: [],
          ads_accounts: [],
          categories: [],
          category_options: [],
        });
      }
      if (url.startsWith("/api/v1/intelligence/products")) {
        if (url.includes("source_code=store_b")) {
          storeBProductRequests.push(url);
        }
        return jsonResponse(EMPTY_PRODUCTS_PAYLOAD);
      }
      if (url.startsWith("/api/v1/sync/status")) {
        return jsonResponse({
          can_trigger_sync: currentAuthMe.can_trigger_sync,
          datasets: [],
          worker: { status: "idle" },
        });
      }
      return jsonResponse({}, 404);
    });

    function LocationReadout() {
      const loc = useLocation();
      return (
        <div data-testid="loc-readout">{`${loc.pathname}${loc.search}`}</div>
      );
    }

    render(
      <AppShellProviders>
        <MemoryRouter
          initialEntries={[
            "/products?store=store_b&from=2026-10-01&to=2026-10-31&q=chair",
          ]}
        >
          <PipRoutes />
          <LocationReadout />
        </MemoryRouter>
      </AppShellProviders>,
    );

    expect(await screen.findByText("Carlos Operator")).toBeInTheDocument();
    expect(screen.getByTestId("loc-readout")).toHaveTextContent(
      "store=store_b",
    );

    const storeBCountBeforeSwitch = storeBProductRequests.length;

    // Now reduce scope / switch to Analyst who only has access to store_a
    currentAuthMe = {
      ...OIDC_ANALYST_ME,
      allowed_source_codes: ["store_a"],
      auth_context_fingerprint: "fp-a-only",
    };

    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });

    expect(await screen.findByText("Elena Analyst")).toBeInTheDocument();

    // URL must safely reconcile store_b -> store_a while preserving from, to, and q
    await waitFor(() => {
      const loc = screen.getByTestId("loc-readout").textContent ?? "";
      expect(loc).toContain("store=store_a");
      expect(loc).toContain("from=2026-10-01");
      expect(loc).toContain("to=2026-10-31");
      expect(loc).toContain("q=chair");
    });

    // Zero new unauthorized store_b product requests after switch
    expect(storeBProductRequests.length).toBe(storeBCountBeforeSwitch);
  });
});
