import {
  Alert,
  Badge,
  Box,
  Button,
  Center,
  Divider,
  Group,
  Loader,
  Paper,
  Stack,
  Text,
  Title,
  useComputedColorScheme,
} from "@mantine/core";
import {
  Clock,
  LogIn,
  LogOut,
  RefreshCw,
  ServerCrash,
  ShieldAlert,
} from "lucide-react";
import { useLocation } from "react-router";
import { useAuth } from "../../auth/authContextState";
import { getSemanticToneColors } from "../../theme/pipTheme";

interface AuthCardFrameProps {
  badgeLabel: string;
  title: string;
  description: string;
  icon: React.ReactNode;
  tone: "neutral" | "accent" | "warn" | "danger";
  children: React.ReactNode;
}

function AuthCardFrame({
  badgeLabel,
  title,
  description,
  icon,
  tone,
  children,
}: AuthCardFrameProps) {
  const computedScheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = computedScheme === "dark";
  const toneColors = getSemanticToneColors(tone, dark);

  return (
    <Box
      component="main"
      aria-label="Authentication"
      mih="100vh"
      px="md"
      py="xl"
      style={{
        backgroundColor: dark ? "#141517" : "#f8fafc",
      }}
    >
      <Center mih="calc(100vh - 64px)">
        <Paper withBorder radius="md" p="xl" w="100%" maw={480} shadow="sm">
          <Stack gap="md">
            <Group justify="space-between" align="center" wrap="nowrap">
              <Group gap="xs" wrap="nowrap">
                <Badge size="lg" variant="filled" color="indigo" radius="sm">
                  PIP
                </Badge>
                <Text size="sm" fw={600}>
                  Product Intelligence Platform
                </Text>
              </Group>
              <Badge
                size="sm"
                radius="sm"
                styles={{
                  root: {
                    backgroundColor: toneColors.bg,
                    color: toneColors.fg,
                    border: `1px solid ${toneColors.bd}`,
                    textTransform: "none",
                  },
                }}
              >
                {badgeLabel}
              </Badge>
            </Group>

            <Divider />

            <Group gap="sm" align="flex-start" wrap="nowrap">
              <Box
                aria-hidden="true"
                p={8}
                style={{
                  borderRadius: 8,
                  backgroundColor: toneColors.bg,
                  color: toneColors.fg,
                  border: `1px solid ${toneColors.bd}`,
                  display: "inline-flex",
                  alignItems: "center",
                  justifyContent: "center",
                  flexShrink: 0,
                }}
              >
                {icon}
              </Box>
              <Stack gap={4}>
                <Title order={1} size="h3" lh={1.25}>
                  {title}
                </Title>
                <Text size="sm" c="dimmed">
                  {description}
                </Text>
              </Stack>
            </Group>

            {children}
          </Stack>
        </Paper>
      </Center>
    </Box>
  );
}

export function AuthGate({ children }: { children: React.ReactNode }) {
  const {
    status,
    me,
    authContextKey,
    errorDetail,
    logoutError,
    revalidate,
    signIn,
    signOut,
  } = useAuth();
  const location = useLocation();
  const computedScheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = computedScheme === "dark";
  const dangerColors = getSemanticToneColors("danger", dark);

  const currentReturnPath = `${location.pathname}${location.search}`;

  if (status === "admitted") {
    return <Box key={authContextKey}>{children}</Box>;
  }

  if (status === "bootstrapping" || status === "signing_out") {
    const label =
      status === "signing_out" ? "Signing out…" : "Verifying session…";
    return (
      <Box
        component="main"
        aria-label="Authentication status"
        mih="100vh"
        px="md"
        py="xl"
        style={{
          backgroundColor: dark ? "#141517" : "#f8fafc",
        }}
      >
        <Center mih="calc(100vh - 64px)">
          <Paper withBorder radius="md" p="xl" w="100%" maw={420}>
            <Stack align="center" gap="sm" role="status" aria-live="polite">
              <Loader size="md" aria-label={label} />
              <Title order={1} size="h4">
                {label}
              </Title>
              <Text size="sm" c="dimmed" ta="center">
                {status === "signing_out"
                  ? "Clearing workspace cache and ending your server session."
                  : "Checking your authentication status before loading workspace data."}
              </Text>
            </Stack>
          </Paper>
        </Center>
      </Box>
    );
  }

  if (status === "unassigned") {
    const identityLabel =
      me?.display_name || me?.email || me?.principal_id || "Signed-in account";
    return (
      <AuthCardFrame
        badgeLabel="Access required"
        title="Access not assigned"
        description="Your organization account is authenticated, but it has not been granted access to Product Intelligence Platform yet."
        icon={<ShieldAlert size={20} />}
        tone="warn"
      >
        <Paper withBorder p="sm" radius="sm">
          <Stack gap={2}>
            <Text size="xs" c="dimmed">
              Signed in as
            </Text>
            <Text size="sm" fw={600}>
              {identityLabel}
            </Text>
            {me?.email && me.email !== identityLabel && (
              <Text size="xs" c="dimmed">
                {me.email}
              </Text>
            )}
          </Stack>
        </Paper>
        <Text size="xs" c="dimmed">
          Contact a PIP administrator to assign your analyst or operator access.
          No commercial or operational workspace data has been loaded.
        </Text>
        <Group justify="space-between" gap="sm" wrap="wrap">
          <Button
            variant="default"
            leftSection={<RefreshCw size={15} />}
            onClick={() => void revalidate()}
          >
            Check access again
          </Button>
          {me?.logout_supported !== false && (
            <Button
              variant="filled"
              color="indigo"
              leftSection={<LogOut size={15} />}
              onClick={() => void signOut()}
            >
              Sign out
            </Button>
          )}
        </Group>
      </AuthCardFrame>
    );
  }

  if (status === "session_expired") {
    return (
      <AuthCardFrame
        badgeLabel="Session expired"
        title="Your session has expired"
        description="Your server session is no longer valid. Local workspace data has been cleared for safety."
        icon={<Clock size={20} />}
        tone="warn"
      >
        <Text size="xs" c="dimmed">
          Sign in again with your organization identity provider to resume where
          you left off.
        </Text>
        <Group justify="flex-end" gap="sm">
          <Button
            variant="filled"
            color="indigo"
            leftSection={<LogIn size={15} />}
            onClick={() => signIn(currentReturnPath)}
          >
            Sign in again
          </Button>
        </Group>
      </AuthCardFrame>
    );
  }

  if (status === "service_unavailable") {
    return (
      <AuthCardFrame
        badgeLabel="Unavailable"
        title="Authentication service unavailable"
        description="Unable to verify your session with the Product Intelligence Platform backend."
        icon={<ServerCrash size={20} />}
        tone="danger"
      >
        {errorDetail && (
          <Alert
            role="alert"
            title="Verification error"
            styles={{
              root: {
                backgroundColor: dangerColors.bg,
                border: `1px solid ${dangerColors.bd}`,
              },
              title: { color: dangerColors.fg },
              message: { color: dangerColors.fg },
            }}
          >
            <Text size="xs" style={{ color: dangerColors.fg }}>
              {errorDetail}
            </Text>
          </Alert>
        )}
        <Group justify="flex-end" gap="sm">
          <Button
            variant="filled"
            color="indigo"
            leftSection={<RefreshCw size={15} />}
            onClick={() => void revalidate()}
          >
            Retry
          </Button>
        </Group>
      </AuthCardFrame>
    );
  }

  // status === "unauthenticated" (with optional logoutError if server sign-out failed)
  if (logoutError) {
    return (
      <AuthCardFrame
        badgeLabel="Sign-out incomplete"
        title="Sign-out could not be confirmed"
        description="Your local workspace cache has been cleared and protected views are closed, but the server could not confirm session revocation."
        icon={<ShieldAlert size={20} />}
        tone="danger"
      >
        <Alert
          role="alert"
          title="Server sign-out error"
          styles={{
            root: {
              backgroundColor: dangerColors.bg,
              border: `1px solid ${dangerColors.bd}`,
            },
            title: { color: dangerColors.fg },
            message: { color: dangerColors.fg },
          }}
        >
          <Text size="xs" style={{ color: dangerColors.fg }}>
            {logoutError}
          </Text>
        </Alert>
        <Group justify="space-between" gap="sm" wrap="wrap">
          <Button
            variant="default"
            leftSection={<LogIn size={15} />}
            onClick={() => signIn(currentReturnPath)}
          >
            Sign in again
          </Button>
          <Button
            variant="filled"
            color="indigo"
            leftSection={<LogOut size={15} />}
            onClick={() => void signOut()}
          >
            Retry sign out
          </Button>
        </Group>
      </AuthCardFrame>
    );
  }

  return (
    <AuthCardFrame
      badgeLabel="Sign in"
      title="Sign in to continue"
      description="Authenticate with your organization identity provider to access the read-only analytical workspace."
      icon={<LogIn size={20} />}
      tone="accent"
    >
      <Text size="xs" c="dimmed">
        Authentication is handled by your organization identity provider. PIP
        never collects or stores your password.
      </Text>
      <Group justify="flex-end" gap="sm">
        <Button
          variant="filled"
          color="indigo"
          leftSection={<LogIn size={15} />}
          onClick={() => signIn(currentReturnPath)}
        >
          Sign in with organization account
        </Button>
      </Group>
    </AuthCardFrame>
  );
}
