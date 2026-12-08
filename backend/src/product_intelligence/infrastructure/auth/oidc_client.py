"""OIDC provider client built on Authlib JOSE and HTTPX with fail-closed validation."""

from __future__ import annotations

import hmac
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import urlencode

import httpx
from joserfc import jwt as jose_jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet

from product_intelligence.domain.auth import (
    OidcFlowError,
    OidcProviderKind,
    OidcVerifiedIdentity,
    derive_canonical_oidc_principal_id,
)

logger = logging.getLogger(__name__)

_ALLOWED_JWT_ALGS: tuple[str, ...] = ("RS256", "ES256")
_CLOCK_SKEW_SECONDS = 60


@dataclass(frozen=True, slots=True)
class _DiscoveryDocument:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    end_session_endpoint: str | None
    fetched_at: float


@dataclass(frozen=True, slots=True)
class _CachedJwks:
    key_set: Any
    fetched_at: float


class AuthlibOidcProviderClient:
    """Maintained Authlib-backed OIDC client with bounded discovery/JWKS caching.

    Never accepts arbitrary browser-supplied issuer/discovery/token URLs, requests only
    minimal identity scopes (`openid profile email`), enforces RS256/ES256 signatures,
    and discards raw provider tokens immediately after extracting verified identity claims.
    """

    def __init__(
        self,
        *,
        provider_kind: OidcProviderKind,
        issuer_url: str,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        tenant_id: str | None = None,
        discovery_url: str | None = None,
        jwks_cache_ttl_seconds: int = 900,
        timeout_seconds: float = 10.0,
        allow_insecure_http: bool = False,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._provider_kind: OidcProviderKind = provider_kind
        self._issuer_url = issuer_url.strip().rstrip("/")
        self._client_id = client_id.strip()
        self._client_secret = client_secret
        self._redirect_uri = redirect_uri.strip()
        self._tenant_id = tenant_id.strip() if tenant_id else None
        self._discovery_url = (
            discovery_url.strip()
            if discovery_url and discovery_url.strip()
            else f"{self._issuer_url}/.well-known/openid-configuration"
        )
        self._cache_ttl = float(jwks_cache_ttl_seconds)
        self._timeout = timeout_seconds
        self._allow_insecure_http = allow_insecure_http
        self._transport = http_transport
        self._discovery: _DiscoveryDocument | None = None
        self._jwks: _CachedJwks | None = None

    def _validate_endpoint_url(self, url: str, label: str) -> str:
        cleaned = url.strip()
        lowered = cleaned.lower()
        if lowered.startswith("https://"):
            return cleaned
        if self._allow_insecure_http and lowered.startswith("http://"):
            return cleaned
        raise OidcFlowError(f"OIDC {label} must use https://.")

    def _http_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self._timeout,
            follow_redirects=False,
            transport=self._transport,
        )

    async def _get_discovery(self, *, force_refresh: bool = False) -> _DiscoveryDocument:
        now = time.monotonic()
        if (
            not force_refresh
            and self._discovery is not None
            and (now - self._discovery.fetched_at) < self._cache_ttl
        ):
            return self._discovery

        url = self._validate_endpoint_url(self._discovery_url, "discovery URL")
        try:
            async with self._http_client() as client:
                resp = await client.get(url, headers={"Accept": "application/json"})
                resp.raise_for_status()
                raw = resp.json()
        except Exception as exc:
            logger.warning("OIDC discovery fetch failed (%s)", type(exc).__name__)
            raise OidcFlowError("Identity provider discovery failed.") from exc

        if not isinstance(raw, dict):
            raise OidcFlowError("Invalid OIDC discovery document.")
        raw_dict = cast(dict[str, Any], raw)

        doc_issuer = str(raw_dict.get("issuer") or "").strip().rstrip("/")
        if doc_issuer != self._issuer_url:
            raise OidcFlowError("OIDC discovery issuer does not match configured trusted issuer.")

        auth_ep = self._validate_endpoint_url(
            str(raw_dict.get("authorization_endpoint") or ""), "authorization_endpoint"
        )
        token_ep = self._validate_endpoint_url(
            str(raw_dict.get("token_endpoint") or ""), "token_endpoint"
        )
        jwks_uri = self._validate_endpoint_url(str(raw_dict.get("jwks_uri") or ""), "jwks_uri")
        raw_end_session = raw_dict.get("end_session_endpoint")
        end_session = (
            self._validate_endpoint_url(str(raw_end_session), "end_session_endpoint")
            if isinstance(raw_end_session, str) and raw_end_session.strip()
            else None
        )

        self._discovery = _DiscoveryDocument(
            issuer=doc_issuer,
            authorization_endpoint=auth_ep,
            token_endpoint=token_ep,
            jwks_uri=jwks_uri,
            end_session_endpoint=end_session,
            fetched_at=now,
        )
        return self._discovery

    async def _get_jwks(self, jwks_uri: str, *, force_refresh: bool = False) -> Any:
        now = time.monotonic()
        if (
            not force_refresh
            and self._jwks is not None
            and (now - self._jwks.fetched_at) < self._cache_ttl
        ):
            return self._jwks.key_set

        try:
            async with self._http_client() as client:
                resp = await client.get(jwks_uri, headers={"Accept": "application/json"})
                resp.raise_for_status()
                raw = resp.json()
            key_set = KeySet.import_key_set(raw)
        except Exception as exc:
            logger.warning("OIDC JWKS fetch failed (%s)", type(exc).__name__)
            raise OidcFlowError("Identity provider signing keys unavailable.") from exc

        self._jwks = _CachedJwks(key_set=key_set, fetched_at=now)
        return key_set

    async def build_authorization_url(
        self,
        *,
        state: str,
        nonce: str,
        code_challenge: str,
    ) -> str:
        discovery = await self._get_discovery()
        params = {
            "client_id": self._client_id,
            "response_type": "code",
            "redirect_uri": self._redirect_uri,
            "scope": "openid profile email",
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        sep = "&" if "?" in discovery.authorization_endpoint else "?"
        return f"{discovery.authorization_endpoint}{sep}{urlencode(params)}"

    async def get_end_session_endpoint(self) -> str | None:
        try:
            discovery = await self._get_discovery()
            return discovery.end_session_endpoint
        except OidcFlowError:
            return None

    async def exchange_code_and_verify_id_token(
        self,
        *,
        code: str,
        code_verifier: str,
        expected_nonce: str,
    ) -> OidcVerifiedIdentity:
        discovery = await self._get_discovery()
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self._redirect_uri,
            "client_id": self._client_id,
            "client_secret": self._client_secret,
            "code_verifier": code_verifier,
        }
        try:
            async with self._http_client() as client:
                resp = await client.post(
                    discovery.token_endpoint,
                    data=form,
                    headers={"Accept": "application/json"},
                )
                if resp.status_code != 200:
                    logger.warning("OIDC token exchange rejected with HTTP %s", resp.status_code)
                    raise OidcFlowError("Identity provider token exchange failed.")
                token_payload = resp.json()
        except OidcFlowError:
            raise
        except Exception as exc:
            logger.warning("OIDC token exchange error (%s)", type(exc).__name__)
            raise OidcFlowError("Identity provider token exchange failed.") from exc

        if not isinstance(token_payload, dict):
            raise OidcFlowError("Invalid OIDC token response.")
        id_token = cast(dict[str, Any], token_payload).get("id_token")
        if not isinstance(id_token, str) or not id_token.strip():
            raise OidcFlowError("Identity provider did not return an ID token.")

        claims = await self._verify_id_token_claims(
            id_token=id_token.strip(),
            jwks_uri=discovery.jwks_uri,
            expected_nonce=expected_nonce,
        )

        canonical_id = derive_canonical_oidc_principal_id(
            provider_kind=self._provider_kind,
            issuer=str(claims.get("iss") or ""),
            subject=str(claims.get("sub") or "") or None,
            tenant_id=str(claims.get("tid") or "") or None,
            object_id=str(claims.get("oid") or "") or None,
            expected_tenant_id=self._tenant_id,
        )

        raw_name = claims.get("name")
        raw_email = claims.get("email") or claims.get("preferred_username")
        display_name = (
            str(raw_name).strip()[:160] if isinstance(raw_name, str) and raw_name.strip() else None
        )
        email = (
            str(raw_email).strip()[:254]
            if isinstance(raw_email, str) and raw_email.strip()
            else None
        )

        return OidcVerifiedIdentity(
            canonical_principal_id=canonical_id,
            issuer=self._issuer_url,
            display_name=display_name,
            email=email,
        )

    async def _verify_id_token_claims(
        self,
        *,
        id_token: str,
        jwks_uri: str,
        expected_nonce: str,
    ) -> dict[str, Any]:
        # Pre-check JWT header alg strictly before decode (reject 'none', HS256, etc.)
        parts = id_token.split(".")
        if len(parts) != 3:
            raise OidcFlowError("Malformed ID token.")
        try:
            import base64

            padded = parts[0] + "=" * (-len(parts[0]) % 4)
            header_raw: object = json.loads(
                base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
            )
        except Exception as exc:
            raise OidcFlowError("Malformed ID token header.") from exc
        if not isinstance(header_raw, dict):
            raise OidcFlowError("Unsupported ID token signing algorithm.")
        header = cast(dict[str, Any], header_raw)
        if header.get("alg") not in _ALLOWED_JWT_ALGS:
            raise OidcFlowError("Unsupported ID token signing algorithm.")

        key_set = await self._get_jwks(jwks_uri, force_refresh=False)
        token_obj: Any = None
        try:
            token_obj = jose_jwt.decode(id_token, key_set, algorithms=list(_ALLOWED_JWT_ALGS))
        except JoseError:
            # Support key rotation: retry once with a forced JWKS refresh
            key_set = await self._get_jwks(jwks_uri, force_refresh=True)
            try:
                token_obj = jose_jwt.decode(id_token, key_set, algorithms=list(_ALLOWED_JWT_ALGS))
            except JoseError as exc:
                raise OidcFlowError("ID token signature verification failed.") from exc

        now = int(time.time())
        claims = cast(dict[str, Any], dict(token_obj.claims))

        # 1. Exact issuer match
        iss = str(claims.get("iss") or "").strip().rstrip("/")
        if iss != self._issuer_url:
            raise OidcFlowError("ID token issuer mismatch.")

        # 2. Exact audience match (+ azp check if multi-audience)
        aud = claims.get("aud")
        if isinstance(aud, str):
            aud_ok = aud == self._client_id
        elif isinstance(aud, list):
            aud_list = [str(a) for a in cast(list[object], aud)]
            aud_ok = self._client_id in aud_list
            if aud_ok and len(aud_list) > 1:
                azp = claims.get("azp")
                aud_ok = isinstance(azp, str) and azp == self._client_id
        else:
            aud_ok = False
        if not aud_ok:
            raise OidcFlowError("ID token audience mismatch.")

        # 3. Expiration, not-before, and issued-at checks (reject booleans which subclass int)
        exp = claims.get("exp")
        if (
            isinstance(exp, bool)
            or not isinstance(exp, (int, float))
            or int(exp) + _CLOCK_SKEW_SECONDS < now
        ):
            raise OidcFlowError("ID token has expired.")
        nbf = claims.get("nbf")
        if nbf is not None and (
            isinstance(nbf, bool)
            or not isinstance(nbf, (int, float))
            or int(nbf) - _CLOCK_SKEW_SECONDS > now
        ):
            raise OidcFlowError("ID token is not yet valid.")
        iat = claims.get("iat")
        if (
            isinstance(iat, bool)
            or not isinstance(iat, (int, float))
            or int(iat) - _CLOCK_SKEW_SECONDS > now
        ):
            raise OidcFlowError("ID token issued-at timestamp is invalid.")

        # 4. Constant-time nonce check
        token_nonce = claims.get("nonce")
        if not isinstance(token_nonce, str) or not hmac.compare_digest(
            token_nonce.encode("utf-8"), expected_nonce.encode("utf-8")
        ):
            raise OidcFlowError("ID token nonce mismatch.")

        return claims
