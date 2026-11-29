import {
  type CSSVariablesResolver,
  type MantineColorScheme,
  createTheme,
} from "@mantine/core";

export type SemanticTone = "neutral" | "accent" | "warn" | "ok" | "danger";

export interface SemanticToneColors {
  bg: string;
  fg: string;
  bd: string;
}

export const PIP_STORAGE_KEYS = {
  colorScheme: "pip.colorScheme",
} as const;

export const SEMANTIC_TONE_PALETTE: Record<
  "light" | "dark",
  Record<SemanticTone, SemanticToneColors>
> = {
  light: {
    neutral: { bg: "#f1f5f9", fg: "#1e293b", bd: "#cbd5e1" },
    accent: { bg: "#e8edff", fg: "#2b42b5", bd: "#91a7ff" },
    warn: { bg: "#fef3c7", fg: "#78350f", bd: "#f59e0b" },
    ok: { bg: "#dcfce7", fg: "#14532d", bd: "#4ade80" },
    danger: { bg: "#fee2e2", fg: "#7f1d1d", bd: "#f87171" },
  },
  dark: {
    neutral: { bg: "#1e293b", fg: "#e2e8f0", bd: "#475569" },
    accent: { bg: "#1e1b4b", fg: "#dbe4ff", bd: "#6366f1" },
    warn: { bg: "#451a03", fg: "#fde68a", bd: "#b45309" },
    ok: { bg: "#052e16", fg: "#bbf7d0", bd: "#15803d" },
    danger: { bg: "#450a0a", fg: "#fecaca", bd: "#b91c1c" },
  },
};

export function getSemanticToneColors(
  tone: SemanticTone,
  dark: boolean,
): SemanticToneColors {
  return SEMANTIC_TONE_PALETTE[dark ? "dark" : "light"][tone];
}

export const pipTheme = createTheme({
  primaryColor: "indigo",
  primaryShade: { light: 8, dark: 5 },
  defaultRadius: "sm",
  focusRing: "auto",
  fontFamily:
    "Inter, -apple-system, BlinkMacSystemFont, Segoe UI, Roboto, sans-serif",
  fontFamilyMonospace:
    "JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace",
  headings: {
    fontFamily:
      "Inter, -apple-system, BlinkMacSystemFont, Segoe UI, Roboto, sans-serif",
    fontWeight: "600",
    sizes: {
      h1: { fontSize: "1.125rem", lineHeight: "1.25" },
      h2: { fontSize: "1.25rem", lineHeight: "1.3" },
      h3: { fontSize: "1rem", lineHeight: "1.35" },
      h4: { fontSize: "0.875rem", lineHeight: "1.4" },
    },
  },
  breakpoints: {
    xs: "36em",
    sm: "48em",
    md: "62em",
    lg: "75em",
    xl: "88em",
  },
  spacing: {
    xs: "0.5rem",
    sm: "0.75rem",
    md: "1rem",
    lg: "1.25rem",
    xl: "1.75rem",
  },
  components: {
    Paper: {
      defaultProps: {
        radius: "md",
      },
    },
    Button: {
      defaultProps: {
        radius: "sm",
      },
    },
    Badge: {
      defaultProps: {
        radius: "sm",
      },
    },
    Tooltip: {
      defaultProps: {
        withArrow: true,
      },
    },
  },
});

/**
 * WCAG 2.2 AA contrast overrides verified in Phase 8B.0 against stock Mantine v8 defaults
 * (stock indigo[6] #4c6ef5 and dimmed #868e96/#828282 fail 4.5:1 text contrast).
 */
export const pipCssVariablesResolver: CSSVariablesResolver = () => ({
  variables: {
    "--pip-layout-max-width": "1560px",
    "--pip-navbar-width": "248px",
  },
  light: {
    "--mantine-color-dimmed": "#475569",
    "--mantine-color-indigo-filled": "#364fc7",
    "--mantine-color-indigo-filled-hover": "#2b42b5",
    "--mantine-color-indigo-light": "#e8edff",
    "--mantine-color-indigo-light-hover": "#dbe4ff",
    "--mantine-color-indigo-light-color": "#2b42b5",
    "--mantine-color-indigo-text": "#364fc7",
    "--pip-surface-subtle": "#f8fafc",
    "--pip-muted-text": "#475569",
    "--pip-border-subtle": "#e2e8f0",
  },
  dark: {
    "--mantine-color-dimmed": "#cbd5e1",
    "--mantine-color-indigo-filled": "#3b5bdb",
    "--mantine-color-indigo-filled-hover": "#4263eb",
    "--mantine-color-indigo-light": "rgba(76, 110, 245, 0.22)",
    "--mantine-color-indigo-light-hover": "rgba(76, 110, 245, 0.3)",
    "--mantine-color-indigo-light-color": "#dbe4ff",
    "--mantine-color-indigo-text": "#bac8ff",
    "--pip-surface-subtle": "#1a1b1e",
    "--pip-muted-text": "#cbd5e1",
    "--pip-border-subtle": "#334155",
  },
});

export function readStoredColorScheme(): "light" | "dark" {
  try {
    const raw = window.localStorage.getItem(PIP_STORAGE_KEYS.colorScheme);
    if (raw === "dark" || raw === "light") {
      return raw;
    }
  } catch {
    // Ignore restricted storage environments.
  }
  return "light";
}

export function writeStoredColorScheme(scheme: MantineColorScheme): void {
  if (scheme !== "light" && scheme !== "dark") return;
  try {
    window.localStorage.setItem(PIP_STORAGE_KEYS.colorScheme, scheme);
  } catch {
    // Ignore restricted storage environments.
  }
}
