import { createContext, useContext } from "react";
import type { AuthMeResponse } from "../api/auth";

export type AuthLifecycleStatus =
  | "bootstrapping"
  | "unauthenticated"
  | "unassigned"
  | "admitted"
  | "session_expired"
  | "service_unavailable"
  | "signing_out";

export interface AuthContextValue {
  status: AuthLifecycleStatus;
  me: AuthMeResponse | null;
  authContextKey: string;
  errorDetail: string | null;
  logoutError: string | null;
  revalidate: (options?: {
    fromUnauthorizedResponse?: boolean;
  }) => Promise<void>;
  signIn: (returnPath?: string) => void;
  signOut: () => Promise<void>;
}

export const AuthContext = createContext<AuthContextValue | null>(null);

export const AUTH_REVALIDATE_INTERVAL_MS = 60_000;
export const AUTH_BROADCAST_CHANNEL_NAME = "pip-auth-events";
export const AUTH_STORAGE_EVENT_KEY = "pip-auth-sync-event";

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return ctx;
}
