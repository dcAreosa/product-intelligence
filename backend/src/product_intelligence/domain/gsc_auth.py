"""Domain contracts for read-only Google Search Console OAuth2 authentication and site listing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

GSC_READONLY_SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"


class GscConfigurationError(ValueError):
    """Raised when GSC OAuth client or token configuration is invalid or missing."""


class GscTransportError(RuntimeError):
    """Raised when GSC OAuth token refresh or Search Console API transport fails."""


@dataclass(frozen=True, slots=True)
class GscOAuthConfig:
    """Validated GSC OAuth2 configuration with redacted path/secret representation."""

    client_secrets_path: str | None = None
    token_path: str | None = None
    timeout_seconds: float = 30.0
    max_retries: int = 3

    def __repr__(self) -> str:
        client_repr = "'[REDACTED]'" if self.client_secrets_path else "None"
        token_repr = "'[REDACTED]'" if self.token_path else "None"
        return (
            "GscOAuthConfig("
            f"client_secrets_path={client_repr}, "
            f"token_path={token_repr}, "
            f"timeout_seconds={self.timeout_seconds!r}, "
            f"max_retries={self.max_retries!r})"
        )

    def redacted_summary(self) -> dict[str, object]:
        """Return safe diagnostic metadata without exposing local credential paths or tokens."""
        return {
            "has_client_secrets_path": bool(self.client_secrets_path),
            "has_token_path": bool(self.token_path),
            "timeout_seconds": self.timeout_seconds,
            "scope": GSC_READONLY_SCOPE,
        }


@dataclass(frozen=True, slots=True)
class GscSiteEntry:
    """Single Search Console property returned by GET /webmasters/v3/sites."""

    site_url: str
    permission_level: str


class GscAccessTokenProvider(Protocol):
    """Port for obtaining read-only OAuth2 bearer tokens for Search Console API calls."""

    def get_access_token(self) -> str:
        """Return a valid OAuth2 access token scoped to webmasters.readonly."""
        ...


class GscSitesClient(Protocol):
    """Port for listing accessible Google Search Console properties."""

    async def list_sites(self) -> tuple[GscSiteEntry, ...]:
        """Return accessible Search Console properties and permission levels."""
        ...
