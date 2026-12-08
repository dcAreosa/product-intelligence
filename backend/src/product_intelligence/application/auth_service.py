"""Application orchestration for server-side OIDC login, session resolution & revocation."""

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from product_intelligence.domain.auth import (
    AnalyticalAuthenticationError,
    AnalyticalAuthorizationError,
    AuthSessionRecord,
    AuthSessionRepository,
    OidcAccessAssignment,
    OidcFlowError,
    OidcFlowRecord,
    OidcProviderClient,
    PrincipalContext,
    validate_safe_return_path,
)

logger = logging.getLogger(__name__)


def _sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _pkce_s256_challenge(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


@dataclass(frozen=True, slots=True)
class LoginStartResult:
    authorization_url: str
    raw_browser_binding: str
    flow_ttl_seconds: int


@dataclass(frozen=True, slots=True)
class CallbackResult:
    admitted: bool
    return_to: str
    raw_session_id: str | None
    principal: PrincipalContext | None
    unassigned_principal_id: str | None = None


@dataclass(frozen=True, slots=True)
class SessionMeStatus:
    authenticated: bool
    admitted: bool
    principal: PrincipalContext | None
    unassigned_principal_id: str | None = None
    unassigned_display_name: str | None = None
    unassigned_email: str | None = None


class AuthService:
    """Orchestrates OIDC Authorization Code + PKCE flows, opaque sessions, and admission."""

    def __init__(
        self,
        *,
        session_repository: AuthSessionRepository,
        oidc_client: OidcProviderClient,
        access_assignments: dict[str, OidcAccessAssignment],
        idle_timeout_minutes: int = 480,
        max_session_hours: int = 24,
        activity_touch_interval_seconds: int = 300,
        flow_ttl_seconds: int = 300,
    ) -> None:
        self._repo = session_repository
        self._oidc = oidc_client
        self._assignments = access_assignments
        self._idle_delta = timedelta(minutes=idle_timeout_minutes)
        self._max_delta = timedelta(hours=max_session_hours)
        self._touch_interval = timedelta(seconds=activity_touch_interval_seconds)
        self._flow_ttl = timedelta(seconds=flow_ttl_seconds)
        self._flow_ttl_seconds = flow_ttl_seconds

    async def start_login(self, *, raw_next: str | None) -> LoginStartResult:
        """Initiate a browser-bound, single-use OIDC Authorization Code + PKCE S256 flow."""
        return_to = validate_safe_return_path(raw_next)
        now = datetime.now(UTC)

        # Bounded opportunistic cleanup of expired flows/sessions
        try:
            await self._repo.cleanup_expired(now=now, max_rows=200)
        except Exception:
            logger.debug("Opportunistic auth cleanup skipped due to transient error.")

        raw_state = secrets.token_urlsafe(32)
        raw_binding = secrets.token_urlsafe(32)
        raw_nonce = secrets.token_urlsafe(32)
        code_verifier = secrets.token_urlsafe(48)
        code_challenge = _pkce_s256_challenge(code_verifier)

        flow = OidcFlowRecord(
            state_hash=_sha256_hex(raw_state),
            browser_binding_hash=_sha256_hex(raw_binding),
            nonce_hash=raw_nonce,  # Stored for exact callback verification, deleted on cleanup
            code_verifier=code_verifier,
            return_to=return_to,
            created_at=now,
            expires_at=now + self._flow_ttl,
        )
        await self._repo.create_flow(flow)

        auth_url = await self._oidc.build_authorization_url(
            state=raw_state,
            nonce=raw_nonce,
            code_challenge=code_challenge,
        )
        return LoginStartResult(
            authorization_url=auth_url,
            raw_browser_binding=raw_binding,
            flow_ttl_seconds=self._flow_ttl_seconds,
        )

    async def complete_callback(
        self,
        *,
        code: str | None,
        state: str | None,
        raw_browser_binding: str | None,
        prior_session_id: str | None = None,
    ) -> CallbackResult:
        """Atomically consume OIDC flow, verify ID token, check admission & issue session."""
        if not code or not code.strip():
            raise OidcFlowError("Missing authorization code.")
        if not state or not state.strip():
            raise OidcFlowError("Missing authorization state.")
        if not raw_browser_binding or not raw_browser_binding.strip():
            raise OidcFlowError("Missing initiating-browser flow binding.")

        now = datetime.now(UTC)
        flow = await self._repo.consume_flow_atomic(
            state_hash=_sha256_hex(state.strip()),
            browser_binding_hash=_sha256_hex(raw_browser_binding.strip()),
            now=now,
        )
        if flow is None:
            raise OidcFlowError("Authorization flow is invalid, expired, or already consumed.")

        # Revoke any pre-existing session cookie to prevent session fixation
        if prior_session_id and prior_session_id.strip():
            await self._repo.revoke_session(
                session_id_hash=_sha256_hex(prior_session_id.strip()),
                revoked_at=now,
                reason="replaced_on_login",
            )

        verified = await self._oidc.exchange_code_and_verify_id_token(
            code=code.strip(),
            code_verifier=flow.code_verifier,
            expected_nonce=flow.nonce_hash,
        )

        # Always create a fresh opaque session ID (session fixation protection)
        raw_session_id = secrets.token_urlsafe(32)
        idle_expires_at = min(now + self._idle_delta, now + self._max_delta)
        absolute_expires_at = now + self._max_delta
        session_record = AuthSessionRecord(
            session_id_hash=_sha256_hex(raw_session_id),
            principal_id=verified.canonical_principal_id,
            issuer=verified.issuer,
            display_name=verified.display_name,
            email=verified.email,
            created_at=now,
            last_activity_at=now,
            idle_expires_at=idle_expires_at,
            absolute_expires_at=absolute_expires_at,
        )

        assignment = self._assignments.get(verified.canonical_principal_id)
        if assignment is None:
            # Store minimal non-admitted session ONLY so /auth/me shows unassigned state,
            # while every analytical/sync endpoint still fails closed with 403!
            await self._repo.create_session(session_record)
            logger.info(
                "OIDC authentication succeeded for unassigned principal_id=%s",
                verified.canonical_principal_id,
            )
            return CallbackResult(
                admitted=False,
                return_to="/access-denied",
                raw_session_id=raw_session_id,
                principal=None,
                unassigned_principal_id=verified.canonical_principal_id,
            )

        await self._repo.create_session(session_record)
        principal = assignment.to_principal(
            display_name=verified.display_name,
            email=verified.email,
        )
        logger.info(
            "OIDC session established for principal_id=%s access_level=%s",
            principal.principal_id,
            assignment.access_level,
        )
        return CallbackResult(
            admitted=True,
            return_to=flow.return_to,
            raw_session_id=raw_session_id,
            principal=principal,
        )

    async def inspect_session(
        self,
        raw_session_id: str | None,
    ) -> SessionMeStatus:
        """Inspect current session for /api/v1/auth/me without extending idle expiry."""
        if not raw_session_id or not raw_session_id.strip():
            return SessionMeStatus(authenticated=False, admitted=False, principal=None)
        record = await self._repo.get_session_by_hash(_sha256_hex(raw_session_id.strip()))
        now = datetime.now(UTC)
        if (
            record is None
            or record.revoked_at is not None
            or now >= record.idle_expires_at
            or now >= record.absolute_expires_at
        ):
            return SessionMeStatus(authenticated=False, admitted=False, principal=None)

        assignment = self._assignments.get(record.principal_id)
        if assignment is None:
            return SessionMeStatus(
                authenticated=True,
                admitted=False,
                principal=None,
                unassigned_principal_id=record.principal_id,
                unassigned_display_name=record.display_name,
                unassigned_email=record.email,
            )

        return SessionMeStatus(
            authenticated=True,
            admitted=True,
            principal=assignment.to_principal(
                display_name=record.display_name,
                email=record.email,
            ),
        )

    async def resolve_session_principal(
        self,
        raw_session_id: str | None,
        *,
        extend_idle_activity: bool,
    ) -> PrincipalContext:
        """Resolve an admitted PrincipalContext from an opaque browser session cookie.

        Re-evaluates current server-side assignments on every request so role/scope changes
        and admission revocations take effect immediately. Throttles `last_activity_at` updates
        and skips extending idle expiry for routine background polling requests.
        """
        if not raw_session_id or not raw_session_id.strip():
            raise AnalyticalAuthenticationError("Authentication session cookie is required.")

        session_hash = _sha256_hex(raw_session_id.strip())
        record = await self._repo.get_session_by_hash(session_hash)
        now = datetime.now(UTC)
        if (
            record is None
            or record.revoked_at is not None
            or now >= record.idle_expires_at
            or now >= record.absolute_expires_at
        ):
            raise AnalyticalAuthenticationError(
                "Authentication session is missing, expired, or revoked."
            )

        assignment = self._assignments.get(record.principal_id)
        if assignment is None:
            raise AnalyticalAuthorizationError(
                f"Principal '{record.principal_id}' is not assigned access to this application."
            )

        if extend_idle_activity and (now - record.last_activity_at) >= self._touch_interval:
            new_idle = min(now + self._idle_delta, record.absolute_expires_at)
            await self._repo.touch_session(
                session_id_hash=session_hash,
                last_activity_at=now,
                idle_expires_at=new_idle,
            )

        return assignment.to_principal(
            display_name=record.display_name,
            email=record.email,
        )

    async def logout(self, raw_session_id: str | None) -> tuple[bool, str | None]:
        """Revoke the active browser session and return optional OIDC end_session_endpoint."""
        revoked = False
        if raw_session_id and raw_session_id.strip():
            revoked = await self._repo.revoke_session(
                session_id_hash=_sha256_hex(raw_session_id.strip()),
                revoked_at=datetime.now(UTC),
                reason="user_logout",
            )
        end_session_url = await self._oidc.get_end_session_endpoint()
        return revoked, end_session_url

    async def revoke_principal_sessions(
        self, *, principal_id: str, reason: str = "admin_revoke"
    ) -> int:
        return await self._repo.revoke_principal_sessions(
            principal_id=principal_id,
            revoked_at=datetime.now(UTC),
            reason=reason,
        )

    async def purge_all_auth_state(self) -> tuple[int, int]:
        return await self._repo.purge_all_auth_state()
