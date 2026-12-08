"""Central caller PrincipalContext, OIDC identity/admission rules, and session ports."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from urllib.parse import unquote

AuthMode = Literal["local_dev", "bearer_token", "oidc_session", "test_context"]
PrincipalRole = Literal["local_analyst", "scoped_analyst", "admin_readonly"]
OidcProviderKind = Literal["entra", "generic"]
AccessLevel = Literal["analyst", "operator"]

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_MAX_PRINCIPAL_ID_LEN = 128
DEFAULT_POST_LOGIN_PATH = "/products"


class AnalyticalAuthenticationError(PermissionError):
    """Raised when caller credentials or browser session are missing, expired, or invalid."""


class AnalyticalAuthorizationError(PermissionError):
    """Raised when an authenticated caller lacks admission or scope for a resource."""


class OidcFlowError(ValueError):
    """Raised when an OIDC authorization flow or callback fails validation."""


@dataclass(frozen=True, slots=True)
class PrincipalContext:
    """Trusted server-side caller identity and analytical scope contract.

    Constructed exclusively from verified authentication/config state — never from
    untrusted HTTP scope headers or LLM-generated tool arguments.
    """

    principal_id: str
    role: PrincipalRole = "scoped_analyst"
    allowed_source_codes: frozenset[str] = frozenset()
    allowed_gsc_properties: frozenset[str] = frozenset()
    allowed_ga4_properties: frozenset[str] = frozenset()
    allowed_ads_accounts: frozenset[str] = frozenset()
    allow_all_scopes: bool = False
    read_only: bool = True
    can_trigger_sync: bool = False
    auth_mode: AuthMode = "local_dev"
    display_name: str | None = None
    email: str | None = None
    auth_context_fingerprint: str | None = None

    def __post_init__(self) -> None:
        if not self.principal_id.strip():
            raise ValueError("principal_id must not be empty.")
        if len(self.principal_id) > _MAX_PRINCIPAL_ID_LEN:
            raise ValueError(f"principal_id must not exceed {_MAX_PRINCIPAL_ID_LEN} characters.")
        if not self.read_only:
            raise ValueError("PrincipalContext analytical contract only permits read_only=True.")

    @classmethod
    def default_local_dev(cls, *, can_trigger_sync: bool = False) -> PrincipalContext:
        """Build the explicit localhost single-user development context (default-deny sync)."""
        fp = compute_auth_context_fingerprint(
            role="local_analyst",
            allow_all_scopes=True,
            allowed_source_codes=frozenset(),
            allowed_gsc_properties=frozenset(),
            allowed_ga4_properties=frozenset(),
            allowed_ads_accounts=frozenset(),
            can_trigger_sync=can_trigger_sync,
        )
        return cls(
            principal_id="local-dev",
            role="local_analyst",
            allow_all_scopes=True,
            read_only=True,
            can_trigger_sync=can_trigger_sync,
            auth_mode="local_dev",
            auth_context_fingerprint=fp,
        )

    @classmethod
    def full_readonly_for_tests(
        cls,
        principal_id: str = "test-suite",
        *,
        can_trigger_sync: bool = False,
    ) -> PrincipalContext:
        """Build an explicit full-scope context for internal automated tests."""
        fp = compute_auth_context_fingerprint(
            role="admin_readonly",
            allow_all_scopes=True,
            allowed_source_codes=frozenset(),
            allowed_gsc_properties=frozenset(),
            allowed_ga4_properties=frozenset(),
            allowed_ads_accounts=frozenset(),
            can_trigger_sync=can_trigger_sync,
        )
        return cls(
            principal_id=principal_id,
            role="admin_readonly",
            allow_all_scopes=True,
            read_only=True,
            can_trigger_sync=can_trigger_sync,
            auth_mode="test_context",
            auth_context_fingerprint=fp,
        )

    def require_sync_trigger(self) -> None:
        """Assert narrow operator capability to enqueue policy-bounded sync jobs (ADR 0012)."""
        if not self.can_trigger_sync:
            raise AnalyticalAuthorizationError(
                f"Principal '{self.principal_id}' is not authorized to trigger synchronization."
            )

    def allows_source(self, source_code: str) -> bool:
        """Return True if the principal may access the given catalog source_code."""
        return self.allow_all_scopes or source_code in self.allowed_source_codes

    def allows_gsc_property(self, property_code: str) -> bool:
        """Return True if the principal may access the given GSC property_code."""
        return self.allow_all_scopes or property_code in self.allowed_gsc_properties

    def allows_ga4_property(self, property_code: str) -> bool:
        """Return True if the principal may access the given GA4 property_code."""
        return self.allow_all_scopes or property_code in self.allowed_ga4_properties

    def allows_ads_account(self, account_code: str) -> bool:
        """Return True if the principal may access the given Google Ads account_code."""
        return self.allow_all_scopes or account_code in self.allowed_ads_accounts

    def require_source(self, source_code: str) -> str:
        """Assert read access to source_code or raise AnalyticalAuthorizationError."""
        if not self.allows_source(source_code):
            raise AnalyticalAuthorizationError(
                f"Principal '{self.principal_id}' is not authorized to access "
                f"source '{source_code}'."
            )
        return source_code

    def require_gsc_property(self, property_code: str) -> str:
        """Assert read access to a GSC property or raise AnalyticalAuthorizationError."""
        if not self.allows_gsc_property(property_code):
            raise AnalyticalAuthorizationError(
                f"Principal '{self.principal_id}' is not authorized to access "
                f"GSC property '{property_code}'."
            )
        return property_code

    def require_ga4_property(self, property_code: str) -> str:
        """Assert read access to a GA4 property or raise AnalyticalAuthorizationError."""
        if not self.allows_ga4_property(property_code):
            raise AnalyticalAuthorizationError(
                f"Principal '{self.principal_id}' is not authorized to access "
                f"GA4 property '{property_code}'."
            )
        return property_code

    def require_ads_account(self, account_code: str) -> str:
        """Assert read access to a Google Ads account or raise AnalyticalAuthorizationError."""
        if not self.allows_ads_account(account_code):
            raise AnalyticalAuthorizationError(
                f"Principal '{self.principal_id}' is not authorized to access "
                f"Google Ads account '{account_code}'."
            )
        return account_code


def compute_auth_context_fingerprint(
    *,
    role: PrincipalRole,
    allow_all_scopes: bool,
    allowed_source_codes: frozenset[str],
    allowed_gsc_properties: frozenset[str],
    allowed_ga4_properties: frozenset[str],
    allowed_ads_accounts: frozenset[str],
    can_trigger_sync: bool,
) -> str:
    """Compute a non-sensitive deterministic fingerprint of effective permissions.

    Allows frontend clients (Phase 4B.3) to detect same-principal permission or scope
    changes without exposing internal secret configuration.
    """
    payload = {
        "role": role,
        "allow_all_scopes": allow_all_scopes,
        "sources": sorted(allowed_source_codes),
        "gsc": sorted(allowed_gsc_properties),
        "ga4": sorted(allowed_ga4_properties),
        "ads": sorted(allowed_ads_accounts),
        "can_trigger_sync": can_trigger_sync,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def derive_canonical_oidc_principal_id(
    *,
    provider_kind: OidcProviderKind,
    issuer: str,
    subject: str | None,
    tenant_id: str | None = None,
    object_id: str | None = None,
    expected_tenant_id: str | None = None,
) -> str:
    """Derive a stable, immutable, <=128-char canonical principal_id from verified OIDC claims.

    - Microsoft Entra ID: validates immutable UUID `tid` and `oid` claims and expected tenant
      -> `entra:<tid>:<oid>` (79 chars).
    - Generic OIDC: binds exact normalized `issuer` + `sub` via unambiguous JSON array encoding
      and full SHA-256 digest -> `oidc:<64-char hex digest>` (69 chars, always fits String(128)).
    """
    normalized_issuer = issuer.strip().rstrip("/")
    if not normalized_issuer:
        raise OidcFlowError("OIDC issuer claim is missing.")

    if provider_kind == "entra":
        tid = (tenant_id or "").strip().lower()
        oid = (object_id or "").strip().lower()
        if not tid or not _UUID_RE.match(tid):
            raise OidcFlowError("Microsoft Entra ID token is missing a valid 'tid' UUID claim.")
        if not oid or not _UUID_RE.match(oid):
            raise OidcFlowError("Microsoft Entra ID token is missing a valid 'oid' UUID claim.")
        if expected_tenant_id is not None:
            exp_tid = expected_tenant_id.strip().lower()
            if tid != exp_tid:
                raise OidcFlowError("Microsoft Entra ID tenant mismatch.")
        return f"entra:{tid}:{oid}"

    raw_sub = (subject or "").strip()
    if not raw_sub:
        raise OidcFlowError("OIDC token is missing a valid 'sub' claim.")
    encoded = json.dumps([normalized_issuer, raw_sub], separators=(",", ":")).encode("utf-8")
    return f"oidc:{hashlib.sha256(encoded).hexdigest()}"


def validate_safe_return_path(raw_next: str | None) -> str:
    """Validate and normalize a post-login destination to a safe relative same-origin path.

    Rejects external URLs, protocol-relative URLs (`//`), backslashes, control characters,
    schemes (`http:`, `javascript:`), and percent-encoded traversal/redirect bypasses.
    Falls back to `DEFAULT_POST_LOGIN_PATH` (`/products`) for missing or empty inputs.
    """
    if raw_next is None or not raw_next.strip():
        return DEFAULT_POST_LOGIN_PATH
    candidate = raw_next.strip()
    if len(candidate) > 512:
        raise OidcFlowError("Return destination exceeds maximum length.")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in candidate):
        raise OidcFlowError("Return destination contains invalid control characters.")
    if not candidate.startswith("/"):
        raise OidcFlowError("Return destination must be a relative path starting with '/'.")
    if candidate.startswith("//") or "\\" in candidate:
        raise OidcFlowError("Protocol-relative or backslash return destinations are forbidden.")
    decoded_once = unquote(candidate)
    decoded_twice = unquote(decoded_once)
    for variant in (candidate, decoded_once, decoded_twice):
        if variant.startswith("//") or "\\" in variant:
            raise OidcFlowError("Encoded redirect bypass detected in return destination.")
        path_part = variant.split("?", 1)[0].split("#", 1)[0]
        if ":" in path_part or path_part.startswith("//"):
            raise OidcFlowError("Scheme or authority component forbidden in return destination.")
        if "/.." in path_part or path_part.endswith("/.."):
            raise OidcFlowError("Path traversal forbidden in return destination.")
    return candidate


@dataclass(frozen=True, slots=True)
class OidcAccessAssignment:
    """Explicit server-side admission & authorization assignment for one canonical identity."""

    subject: str
    access_level: AccessLevel
    allowed_source_codes: frozenset[str]
    allowed_gsc_properties: frozenset[str] = frozenset()
    allowed_ga4_properties: frozenset[str] = frozenset()
    allowed_ads_accounts: frozenset[str] = frozenset()

    @property
    def can_trigger_sync(self) -> bool:
        return self.access_level == "operator"

    def to_principal(
        self,
        *,
        display_name: str | None = None,
        email: str | None = None,
    ) -> PrincipalContext:
        fp = compute_auth_context_fingerprint(
            role="scoped_analyst",
            allow_all_scopes=False,
            allowed_source_codes=self.allowed_source_codes,
            allowed_gsc_properties=self.allowed_gsc_properties,
            allowed_ga4_properties=self.allowed_ga4_properties,
            allowed_ads_accounts=self.allowed_ads_accounts,
            can_trigger_sync=self.can_trigger_sync,
        )
        return PrincipalContext(
            principal_id=self.subject,
            role="scoped_analyst",
            allowed_source_codes=self.allowed_source_codes,
            allowed_gsc_properties=self.allowed_gsc_properties,
            allowed_ga4_properties=self.allowed_ga4_properties,
            allowed_ads_accounts=self.allowed_ads_accounts,
            allow_all_scopes=False,
            read_only=True,
            can_trigger_sync=self.can_trigger_sync,
            auth_mode="oidc_session",
            display_name=display_name,
            email=email,
            auth_context_fingerprint=fp,
        )


@dataclass(frozen=True, slots=True)
class OidcVerifiedIdentity:
    """Verified, minimal identity claims extracted from a validated OIDC ID token."""

    canonical_principal_id: str
    issuer: str
    display_name: str | None = None
    email: str | None = None


@dataclass(frozen=True, slots=True)
class OidcFlowRecord:
    """Short-lived server-side OIDC authorization flow state."""

    state_hash: str
    browser_binding_hash: str
    nonce_hash: str
    code_verifier: str
    return_to: str
    created_at: datetime
    expires_at: datetime
    consumed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class AuthSessionRecord:
    """Server-side opaque browser session stored strictly by SHA-256 hash."""

    session_id_hash: str
    principal_id: str
    issuer: str
    display_name: str | None
    email: str | None
    created_at: datetime
    last_activity_at: datetime
    idle_expires_at: datetime
    absolute_expires_at: datetime
    revoked_at: datetime | None = None
    revoked_reason: str | None = None


class OidcProviderClient(Protocol):
    """Port for OIDC discovery, auth URL construction, code exchange & ID token validation."""

    async def build_authorization_url(
        self,
        *,
        state: str,
        nonce: str,
        code_challenge: str,
    ) -> str: ...

    async def exchange_code_and_verify_id_token(
        self,
        *,
        code: str,
        code_verifier: str,
        expected_nonce: str,
    ) -> OidcVerifiedIdentity: ...

    async def get_end_session_endpoint(self) -> str | None: ...


class AuthSessionRepository(Protocol):
    """Port for narrow authentication-flow and opaque session persistence."""

    async def create_flow(self, flow: OidcFlowRecord) -> None: ...

    async def consume_flow_atomic(
        self,
        *,
        state_hash: str,
        browser_binding_hash: str,
        now: datetime,
    ) -> OidcFlowRecord | None: ...

    async def create_session(self, session: AuthSessionRecord) -> None: ...

    async def get_session_by_hash(self, session_id_hash: str) -> AuthSessionRecord | None: ...

    async def touch_session(
        self,
        *,
        session_id_hash: str,
        last_activity_at: datetime,
        idle_expires_at: datetime,
    ) -> None: ...

    async def revoke_session(
        self,
        *,
        session_id_hash: str,
        revoked_at: datetime,
        reason: str,
    ) -> bool: ...

    async def revoke_principal_sessions(
        self,
        *,
        principal_id: str,
        revoked_at: datetime,
        reason: str,
    ) -> int: ...

    async def purge_all_auth_state(self) -> tuple[int, int]: ...

    async def cleanup_expired(self, *, now: datetime, max_rows: int = 500) -> tuple[int, int]: ...
