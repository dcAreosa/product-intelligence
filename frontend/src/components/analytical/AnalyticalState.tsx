import {
  Alert,
  Button,
  Code,
  Group,
  Loader,
  Paper,
  Stack,
  Text,
  Title,
  useComputedColorScheme,
} from "@mantine/core";
import { AlertTriangle, Inbox, Lock, RefreshCw, Slash } from "lucide-react";
import type { ReactNode } from "react";
import type { TranslatedApiError } from "../../query/errorTranslation";
import { getSemanticToneColors } from "../../theme/pipTheme";

export type AnalyticalStateKind =
  "loading" | "empty" | "error" | "unavailable" | "unauthorized";

export interface AnalyticalStateProps {
  kind: AnalyticalStateKind;
  title: string;
  description?: string;
  error?: TranslatedApiError | null;
  actionLabel?: string;
  onAction?: () => void;
  secondaryAction?: ReactNode;
}

export function AnalyticalState({
  kind,
  title,
  description,
  error,
  actionLabel,
  onAction,
  secondaryAction,
}: AnalyticalStateProps) {
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";

  if (kind === "loading") {
    return (
      <Paper withBorder p="lg" role="status" aria-live="polite">
        <Group gap="sm">
          <Loader size="sm" />
          <div>
            <Text size="sm" fw={600}>
              {title}
            </Text>
            {description && (
              <Text size="xs" c="dimmed">
                {description}
              </Text>
            )}
          </div>
        </Group>
      </Paper>
    );
  }

  if (kind === "error" || kind === "unauthorized") {
    const tone = kind === "unauthorized" ? "warn" : "danger";
    const colors = getSemanticToneColors(tone, dark);
    const Icon = kind === "unauthorized" ? Lock : AlertTriangle;

    return (
      <Alert
        role="alert"
        icon={<Icon size={16} />}
        title={error?.title ?? title}
        styles={{
          root: {
            backgroundColor: colors.bg,
            border: `1px solid ${colors.bd}`,
          },
          icon: { color: colors.fg },
          title: { color: colors.fg },
          message: { color: colors.fg },
        }}
      >
        <Stack gap="xs">
          <Text size="xs" style={{ color: colors.fg }}>
            {error?.detail ?? description}
          </Text>
          {error?.requestId && (
            <Group gap={6}>
              <Text size="xs" fw={600} style={{ color: colors.fg }}>
                Request ID:
              </Text>
              <Code style={{ fontSize: 11 }}>{error.requestId}</Code>
            </Group>
          )}
          {(onAction || secondaryAction) && (
            <Group gap="xs" mt={4}>
              {onAction && (
                <Button
                  size="xs"
                  variant="default"
                  leftSection={<RefreshCw size={13} />}
                  onClick={onAction}
                >
                  {actionLabel ?? "Retry"}
                </Button>
              )}
              {secondaryAction}
            </Group>
          )}
        </Stack>
      </Alert>
    );
  }

  const Icon = kind === "unavailable" ? Slash : Inbox;

  return (
    <Paper withBorder p="lg">
      <Stack gap="xs" align="flex-start">
        <Group gap="xs">
          <Icon size={16} aria-hidden="true" />
          <Title order={3} size="h4">
            {title}
          </Title>
        </Group>
        {description && (
          <Text size="xs" c="dimmed" maw={640}>
            {description}
          </Text>
        )}
        {(onAction || secondaryAction) && (
          <Group gap="xs" mt={4}>
            {onAction && (
              <Button size="xs" variant="default" onClick={onAction}>
                {actionLabel ?? "Reset"}
              </Button>
            )}
            {secondaryAction}
          </Group>
        )}
      </Stack>
    </Paper>
  );
}
