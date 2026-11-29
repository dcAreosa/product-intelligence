import { Badge, useComputedColorScheme } from "@mantine/core";
import type { ReactNode } from "react";
import { type SemanticTone, getSemanticToneColors } from "../../theme/pipTheme";

export interface SemanticPillProps {
  tone: SemanticTone;
  children: ReactNode;
  ariaLabel?: string;
}

export function SemanticPill({ tone, children, ariaLabel }: SemanticPillProps) {
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const colors = getSemanticToneColors(tone, scheme === "dark");

  return (
    <Badge
      size="xs"
      radius="sm"
      aria-label={ariaLabel}
      styles={{
        root: {
          backgroundColor: colors.bg,
          color: colors.fg,
          border: `1px solid ${colors.bd}`,
          textTransform: "none",
          fontWeight: 600,
          overflow: "visible",
          flexShrink: 0,
          whiteSpace: "nowrap",
        },
        label: {
          overflow: "visible",
          textOverflow: "clip",
        },
      }}
    >
      {children}
    </Badge>
  );
}
