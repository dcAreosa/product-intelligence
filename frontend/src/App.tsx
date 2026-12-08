import { MantineProvider } from "@mantine/core";
import type { QueryClient } from "@tanstack/react-query";
import { BrowserRouter } from "react-router";
import { AuthProvider } from "./auth/AuthContext";
import { PipRoutes } from "./routing/appRoutes";
import {
  pipCssVariablesResolver,
  pipTheme,
  readStoredColorScheme,
} from "./theme/pipTheme";

export interface AppShellProvidersProps {
  queryClient?: QueryClient;
  defaultColorScheme?: "light" | "dark";
  navigateExternal?: (url: string) => void;
  children: React.ReactNode;
}

export function AppShellProviders({
  queryClient,
  defaultColorScheme,
  navigateExternal,
  children,
}: AppShellProvidersProps) {
  const resolvedScheme = defaultColorScheme ?? readStoredColorScheme();

  return (
    <MantineProvider
      theme={pipTheme}
      cssVariablesResolver={pipCssVariablesResolver}
      defaultColorScheme={resolvedScheme}
    >
      <AuthProvider
        initialQueryClient={queryClient}
        navigateExternal={navigateExternal}
      >
        {children}
      </AuthProvider>
    </MantineProvider>
  );
}

export function App() {
  return (
    <AppShellProviders>
      <BrowserRouter>
        <PipRoutes />
      </BrowserRouter>
    </AppShellProviders>
  );
}

export default App;
