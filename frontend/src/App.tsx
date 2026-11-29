import { MantineProvider } from "@mantine/core";
import { type QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { BrowserRouter } from "react-router";
import { createPipQueryClient } from "./query/queryPolicies";
import { PipRoutes } from "./routing/appRoutes";
import {
  pipCssVariablesResolver,
  pipTheme,
  readStoredColorScheme,
} from "./theme/pipTheme";

export interface AppShellProvidersProps {
  queryClient?: QueryClient;
  defaultColorScheme?: "light" | "dark";
  children: React.ReactNode;
}

export function AppShellProviders({
  queryClient,
  defaultColorScheme,
  children,
}: AppShellProvidersProps) {
  const [internalClient] = useState<QueryClient>(() => createPipQueryClient());
  const resolvedScheme = defaultColorScheme ?? readStoredColorScheme();

  return (
    <MantineProvider
      theme={pipTheme}
      cssVariablesResolver={pipCssVariablesResolver}
      defaultColorScheme={resolvedScheme}
    >
      <QueryClientProvider client={queryClient ?? internalClient}>
        {children}
      </QueryClientProvider>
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
