"""Comprehensive positive & negative security tests for Phase 4B.2 OIDC auth and sessions."""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from joserfc import jwt as jose_jwt
from joserfc.jwk import RSAKey

from product_intelligence.application.auth_service import (
    AuthService,
    _sha256_hex,  # pyright: ignore[reportPrivateUsage]
)
from product_intelligence.domain.auth import (
    AnalyticalAuthenticationError,
    AnalyticalAuthorizationError,
    AuthSessionRecord,
    OidcFlowError,
    derive_canonical_oidc_principal_id,
    validate_safe_return_path,
)
from product_intelligence.infrastructure.auth import AuthlibOidcProviderClient
from product_intelligence.infrastructure.config import Settings, get_settings
from product_intelligence.infrastructure.db.auth_repository import SqlAlchemyAuthSessionRepository
from product_intelligence.infrastructure.db.session import DatabaseManager
from product_intelligence.main import create_app

TENANT_ID = "11111111-2222-3333-4444-555555555555"
ANALYST_OID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
OPERATOR_OID = "99999999-8888-7777-6666-555555555555"
UNASSIGNED_OID = "00000000-1111-2222-3333-444444444444"
ISSUER_URL = f"https://login.microsoftonline.com/{TENANT_ID}/v2.0"
CLIENT_ID = "pip-pilot-client-id"
CLIENT_SECRET = "super-secret-client-credential"
REDIRECT_URI = "https://pip.zoca.internal/api/v1/auth/callback"


def _generate_rsa_jwk(kid: str) -> tuple[RSAKey, dict[str, Any]]:
    key = RSAKey.generate_key(2048, parameters={"kid": kid, "use": "sig", "alg": "RS256"})
    return key, key.as_dict(private=False)


def _sign_id_token(
    priv_jwk: RSAKey,
    claims: dict[str, Any],
    *,
    alg: str = "RS256",
    kid: str = "key-1",
) -> str:
    return jose_jwt.encode({"alg": alg, "kid": kid, "typ": "JWT"}, claims, priv_jwk)


@pytest.fixture
async def test_db_manager() -> AsyncIterator[DatabaseManager]:
    db_name = os.environ.get("TEST_POSTGRES_DB", "product_intelligence_test")
    assert "test" in db_name.lower(), "Integration tests must target a dedicated test database."
    settings = Settings(postgres_db=db_name)
    manager = DatabaseManager(settings.database_url)
    try:
        yield manager
    finally:
        await manager.dispose()


def _make_mock_oidc_transport(
    *,
    jwks_keys_fn: Any,
    id_token_factory: Any,
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/.well-known/openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER_URL,
                    "authorization_endpoint": f"{ISSUER_URL}/authorize",
                    "token_endpoint": f"{ISSUER_URL}/token",
                    "jwks_uri": f"{ISSUER_URL}/keys",
                    "end_session_endpoint": f"{ISSUER_URL}/logout",
                },
            )
        if url.endswith("/keys"):
            return httpx.Response(200, json={"keys": jwks_keys_fn()})
        if url.endswith("/token"):
            body = parse_qs(request.content.decode("utf-8"))
            code = body.get("code", [""])[0]
            verifier = body.get("code_verifier", [""])[0]
            return httpx.Response(
                200,
                json={
                    "token_type": "Bearer",
                    "id_token": id_token_factory(code, verifier),
                },
            )
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def _base_oidc_settings(**overrides: Any) -> Settings:
    analyst_sub = f"entra:{TENANT_ID}:{ANALYST_OID}"
    operator_sub = f"entra:{TENANT_ID}:{OPERATOR_OID}"
    assignments = [
        {
            "subject": analyst_sub,
            "access_level": "analyst",
            "allowed_source_codes": ["demo_woo"],
            "allowed_gsc_properties": ["demo-gsc"],
            "allowed_ga4_properties": ["demo-ga4"],
            "allowed_ads_accounts": ["demo-ads"],
        },
        {
            "subject": operator_sub,
            "access_level": "operator",
            "allowed_source_codes": ["demo_woo"],
            "allowed_gsc_properties": ["demo-gsc"],
            "allowed_ga4_properties": ["demo-ga4"],
            "allowed_ads_accounts": ["demo-ads"],
        },
    ]
    params: dict[str, Any] = {
        "app_env": "test",
        "auth_mode": "oidc_session",
        "oidc_provider_kind": "entra",
        "oidc_issuer_url": ISSUER_URL,
        "oidc_tenant_id": TENANT_ID,
        "oidc_client_id": CLIENT_ID,
        "oidc_client_secret": CLIENT_SECRET,
        "oidc_redirect_uri": REDIRECT_URI,
        "oidc_cookie_secure": False,
        "oidc_access_assignments_json": json.dumps(assignments),
        "sync_trigger_allowed_origins": "http://testserver,https://pip.zoca.internal",
        "sync_trigger_allowed_hosts": "testserver,pip.zoca.internal",
    }
    params.update(overrides)
    return Settings(**params)


def test_safe_return_path_rejects_open_redirect_variants() -> None:
    assert validate_safe_return_path(None) == "/products"
    assert validate_safe_return_path("") == "/products"
    assert validate_safe_return_path("/products?store=zoca&q=mesa") == "/products?store=zoca&q=mesa"
    assert validate_safe_return_path("/data-sources") == "/data-sources"

    for bad in (
        "https://evil.example/phish",
        "http://evil.example/",
        "//evil.example/phish",
        "/\\evil.example",
        "/%2f%2fevil.example",
        "/%252f%252fevil.example",
        "/products/../../etc/passwd",
        "javascript:alert(1)",
        "/javascript:alert(1)",
        "/products\r\nSet-Cookie: a=b",
    ):
        with pytest.raises(OidcFlowError):
            validate_safe_return_path(bad)


def test_canonical_principal_id_derivation_entra_and_generic() -> None:
    entra_id = derive_canonical_oidc_principal_id(
        provider_kind="entra",
        issuer=ISSUER_URL,
        subject="pairwise-sub",
        tenant_id=TENANT_ID.upper(),
        object_id=ANALYST_OID.upper(),
        expected_tenant_id=TENANT_ID,
    )
    assert entra_id == f"entra:{TENANT_ID}:{ANALYST_OID}"
    assert len(entra_id) == 79

    # Wrong tenant fails closed
    with pytest.raises(OidcFlowError, match="tenant mismatch"):
        derive_canonical_oidc_principal_id(
            provider_kind="entra",
            issuer=ISSUER_URL,
            subject="x",
            tenant_id="99999999-9999-9999-9999-999999999999",
            object_id=ANALYST_OID,
            expected_tenant_id=TENANT_ID,
        )

    # Generic OIDC uses unambiguous JSON [issuer, sub] + full 64-char SHA-256 digest (69 chars)
    long_sub = "user-" + ("x" * 200)
    gen_id = derive_canonical_oidc_principal_id(
        provider_kind="generic",
        issuer="https://idp.example.com",
        subject=long_sub,
    )
    gen_id_same = derive_canonical_oidc_principal_id(
        provider_kind="generic",
        issuer="https://idp.example.com/",
        subject=long_sub,
    )
    gen_id_other_issuer = derive_canonical_oidc_principal_id(
        provider_kind="generic",
        issuer="https://other.example.com",
        subject=long_sub,
    )
    assert gen_id.startswith("oidc:")
    assert len(gen_id) == 69
    assert gen_id == gen_id_same
    assert gen_id != gen_id_other_issuer


def test_uvicorn_access_log_redacts_oidc_callback_query_params() -> None:
    import logging

    from product_intelligence.infrastructure.logging import (
        _SensitiveAuthRedactionFilter,  # pyright: ignore[reportPrivateUsage]
    )

    flt = _SensitiveAuthRedactionFilter()
    record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=(
            "127.0.0.1:1234",
            "GET",
            "/api/v1/auth/callback?code=SUPER_SECRET_CODE&state=SECRET_STATE_VAL",
            "1.1",
            302,
        ),
        exc_info=None,
    )
    assert flt.filter(record) is True
    rendered = record.getMessage()
    assert "SUPER_SECRET_CODE" not in rendered
    assert "SECRET_STATE_VAL" not in rendered
    assert "code=[REDACTED]" in rendered
    assert "state=[REDACTED]" in rendered


def test_settings_reject_malformed_duplicate_contradictory_and_insecure_oidc_configs() -> None:
    # Contradictory access_level vs can_trigger_sync
    with pytest.raises(ValueError, match="Contradictory"):
        _base_oidc_settings(
            oidc_access_assignments_json=json.dumps(
                [
                    {
                        "subject": f"entra:{TENANT_ID}:{ANALYST_OID}",
                        "access_level": "analyst",
                        "allowed_source_codes": ["demo_woo"],
                        "can_trigger_sync": True,
                    }
                ]
            )
        )

    # Duplicate subject
    with pytest.raises(ValueError, match="Duplicate"):
        _base_oidc_settings(
            oidc_access_assignments_json=json.dumps(
                [
                    {
                        "subject": f"entra:{TENANT_ID}:{ANALYST_OID}",
                        "access_level": "analyst",
                        "allowed_source_codes": ["demo_woo"],
                    },
                    {
                        "subject": f"entra:{TENANT_ID}:{ANALYST_OID}",
                        "access_level": "operator",
                        "allowed_source_codes": ["demo_woo"],
                    },
                ]
            )
        )

    # Email as subject rejected
    with pytest.raises(ValueError, match="email address"):
        _base_oidc_settings(
            oidc_access_assignments_json=json.dumps(
                [
                    {
                        "subject": "alice@example.com",
                        "access_level": "analyst",
                        "allowed_source_codes": ["demo_woo"],
                    }
                ]
            )
        )

    # Production rejects insecure HTTP test flag and insecure cookie flag
    with pytest.raises(ValueError, match="strictly forbidden in production"):
        _base_oidc_settings(
            app_env="production",
            postgres_password="strong-prod-password",
            oidc_cookie_secure=True,
            oidc_allow_insecure_http_for_tests=True,
        )
    with pytest.raises(ValueError, match="OIDC_COOKIE_SECURE must be true"):
        _base_oidc_settings(
            app_env="production",
            postgres_password="strong-prod-password",
            oidc_cookie_secure=False,
        )


async def test_authlib_oidc_client_validates_claims_rotation_and_rejects_bad_tokens() -> None:
    priv1, pub1 = _generate_rsa_jwk("key-1")
    priv2, pub2 = _generate_rsa_jwk("key-2")
    active_keys = [pub1]
    now = int(time.time())

    def make_claims(**overrides: Any) -> dict[str, Any]:
        c: dict[str, Any] = {
            "iss": ISSUER_URL,
            "aud": CLIENT_ID,
            "sub": "pairwise-1",
            "tid": TENANT_ID,
            "oid": ANALYST_OID,
            "nonce": "expected-nonce-123",
            "iat": now - 5,
            "nbf": now - 5,
            "exp": now + 300,
            "name": "Alice Analyst",
            "email": "alice@example.com",
        }
        c.update(overrides)
        return c

    current_token = ""

    def _id_token_factory(_c: str, _v: str) -> str:
        return current_token

    transport = _make_mock_oidc_transport(
        jwks_keys_fn=lambda: active_keys,
        id_token_factory=_id_token_factory,
    )
    client = AuthlibOidcProviderClient(
        provider_kind="entra",
        issuer_url=ISSUER_URL,
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        redirect_uri=REDIRECT_URI,
        tenant_id=TENANT_ID,
        http_transport=transport,
    )

    # 1. Valid token succeeds
    current_token = _sign_id_token(priv1, make_claims(), kid="key-1")
    ident = await client.exchange_code_and_verify_id_token(
        code="code-ok", code_verifier="ver-1", expected_nonce="expected-nonce-123"
    )
    assert ident.canonical_principal_id == f"entra:{TENANT_ID}:{ANALYST_OID}"
    assert ident.display_name == "Alice Analyst"

    # 2. Key rotation: server rotates to key-2, client refreshes JWKS automatically
    active_keys = [pub2]
    current_token = _sign_id_token(priv2, make_claims(), kid="key-2")
    ident2 = await client.exchange_code_and_verify_id_token(
        code="code-rot", code_verifier="ver-2", expected_nonce="expected-nonce-123"
    )
    assert ident2.canonical_principal_id == f"entra:{TENANT_ID}:{ANALYST_OID}"

    # 2b. Multi-audience token with matching azp succeeds
    current_token = _sign_id_token(
        priv2, make_claims(aud=[CLIENT_ID, "secondary-aud"], azp=CLIENT_ID), kid="key-2"
    )
    ident_multi = await client.exchange_code_and_verify_id_token(
        code="code-multi-aud", code_verifier="ver-3", expected_nonce="expected-nonce-123"
    )
    assert ident_multi.canonical_principal_id == f"entra:{TENANT_ID}:{ANALYST_OID}"

    # 3. Negative JWT checks: wrong iss/aud/tid/azp, missing/future/bool iat, expired, premature,
    # bad nonce/sig, alg=none
    missing_iat_claims = make_claims()
    missing_iat_claims.pop("iat")
    bad_cases: list[tuple[str, str]] = [
        ("wrong_iss", _sign_id_token(priv2, make_claims(iss="https://evil.example"), kid="key-2")),
        ("wrong_aud", _sign_id_token(priv2, make_claims(aud="other-client"), kid="key-2")),
        (
            "multi_aud_missing_azp",
            _sign_id_token(priv2, make_claims(aud=[CLIENT_ID, "other-aud"]), kid="key-2"),
        ),
        (
            "multi_aud_wrong_azp",
            _sign_id_token(
                priv2,
                make_claims(aud=[CLIENT_ID, "other-aud"], azp="other-client"),
                kid="key-2",
            ),
        ),
        ("missing_iat", _sign_id_token(priv2, missing_iat_claims, kid="key-2")),
        ("future_iat", _sign_id_token(priv2, make_claims(iat=now + 300), kid="key-2")),
        ("bool_iat", _sign_id_token(priv2, make_claims(iat=True), kid="key-2")),
        (
            "wrong_tid",
            _sign_id_token(
                priv2, make_claims(tid="99999999-0000-0000-0000-000000000000"), kid="key-2"
            ),
        ),
        ("expired", _sign_id_token(priv2, make_claims(exp=now - 300), kid="key-2")),
        ("premature", _sign_id_token(priv2, make_claims(nbf=now + 300), kid="key-2")),
        ("bad_nonce", _sign_id_token(priv2, make_claims(nonce="wrong-nonce"), kid="key-2")),
        ("wrong_sig", _sign_id_token(priv1, make_claims(), kid="key-2")),
        ("alg_none", "eyJhbGciOiJub25lIiwidHlwIjoiSldUIn0.eyJzdWIiOiIxIn0."),
    ]
    for label, tok in bad_cases:
        current_token = tok
        with pytest.raises(OidcFlowError, match=r"."):
            await client.exchange_code_and_verify_id_token(
                code=f"code-{label}",
                code_verifier="ver",
                expected_nonce="expected-nonce-123",
            )

    # 4. Discovery issuer consistency & trusted HTTPS provider endpoints
    def _bad_discovery_handler(payload: dict[str, Any]) -> httpx.MockTransport:
        return httpx.MockTransport(lambda _req: httpx.Response(200, json=payload))

    mismatched_iss_client = AuthlibOidcProviderClient(
        provider_kind="entra",
        issuer_url=ISSUER_URL,
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        redirect_uri=REDIRECT_URI,
        tenant_id=TENANT_ID,
        http_transport=_bad_discovery_handler(
            {
                "issuer": "https://other-issuer.example/v2.0",
                "authorization_endpoint": f"{ISSUER_URL}/authorize",
                "token_endpoint": f"{ISSUER_URL}/token",
                "jwks_uri": f"{ISSUER_URL}/jwks",
            }
        ),
    )
    with pytest.raises(OidcFlowError, match="issuer"):
        await mismatched_iss_client.build_authorization_url(
            state="s", nonce="n", code_challenge="c"
        )

    insecure_ep_client = AuthlibOidcProviderClient(
        provider_kind="entra",
        issuer_url=ISSUER_URL,
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        redirect_uri=REDIRECT_URI,
        tenant_id=TENANT_ID,
        http_transport=_bad_discovery_handler(
            {
                "issuer": ISSUER_URL,
                "authorization_endpoint": f"{ISSUER_URL}/authorize",
                "token_endpoint": "http://insecure.example/token",
                "jwks_uri": f"{ISSUER_URL}/jwks",
            }
        ),
    )
    with pytest.raises(OidcFlowError, match="https://"):
        await insecure_ep_client.build_authorization_url(state="s", nonce="n", code_challenge="c")


async def test_postgres_oidc_flow_atomicity_sessions_revocation_and_idle_policy(
    test_db_manager: DatabaseManager,
) -> None:
    """Verify PostgreSQL flow single-use/concurrency, idle vs polling, revocation & purge."""
    priv1, pub1 = _generate_rsa_jwk("key-1")
    now = int(time.time())
    captured_nonce = ""

    def token_factory(_code: str, _ver: str) -> str:
        return _sign_id_token(
            priv1,
            {
                "iss": ISSUER_URL,
                "aud": CLIENT_ID,
                "sub": "sub-op",
                "tid": TENANT_ID,
                "oid": OPERATOR_OID,
                "nonce": captured_nonce,
                "iat": now - 5,
                "exp": now + 300,
                "name": "Oscar Operator",
                "email": "oscar@example.com",
            },
            kid="key-1",
        )

    transport = _make_mock_oidc_transport(
        jwks_keys_fn=lambda: [pub1], id_token_factory=token_factory
    )
    oidc_client = AuthlibOidcProviderClient(
        provider_kind="entra",
        issuer_url=ISSUER_URL,
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        redirect_uri=REDIRECT_URI,
        tenant_id=TENANT_ID,
        http_transport=transport,
    )
    settings = _base_oidc_settings()
    repo = SqlAlchemyAuthSessionRepository(test_db_manager.session_factory)
    await repo.purge_all_auth_state()

    service_worker_a = AuthService(
        session_repository=repo,
        oidc_client=oidc_client,
        access_assignments=settings.parse_oidc_access_assignments(),
        idle_timeout_minutes=480,
        max_session_hours=24,
        activity_touch_interval_seconds=0,
    )
    service_worker_b = AuthService(
        session_repository=repo,
        oidc_client=oidc_client,
        access_assignments=settings.parse_oidc_access_assignments(),
    )

    # 1. Start login & extract state/nonce
    start = await service_worker_a.start_login(raw_next="/data-sources")
    qs = parse_qs(urlparse(start.authorization_url).query)
    state = qs["state"][0]
    captured_nonce = qs["nonce"][0]
    assert qs["code_challenge_method"] == ["S256"]
    assert qs["scope"] == ["openid profile email"]

    # 2. Missing browser binding fails closed (flow remains unconsumed for valid browser)
    with pytest.raises(OidcFlowError):
        await service_worker_a.complete_callback(
            code="c1", state=state, raw_browser_binding="wrong-binding"
        )

    # 3. Concurrent callback race: strictly ONE succeeds, ONE fails!
    r1, r2 = await asyncio.gather(
        service_worker_a.complete_callback(
            code="c1", state=state, raw_browser_binding=start.raw_browser_binding
        ),
        service_worker_b.complete_callback(
            code="c1", state=state, raw_browser_binding=start.raw_browser_binding
        ),
        return_exceptions=True,
    )
    successes = [r for r in (r1, r2) if not isinstance(r, BaseException)]
    failures = [r for r in (r1, r2) if isinstance(r, OidcFlowError)]
    assert len(successes) == 1
    assert len(failures) == 1
    cb = successes[0]
    assert cb.admitted is True
    assert cb.raw_session_id is not None
    assert cb.return_to == "/data-sources"

    # 4. Cross-worker session resolution succeeds on worker B
    p_b = await service_worker_b.resolve_session_principal(
        cb.raw_session_id, extend_idle_activity=False
    )
    assert p_b.principal_id == f"entra:{TENANT_ID}:{OPERATOR_OID}"
    assert p_b.can_trigger_sync is True

    # 5. Routine polling (extend_idle_activity=False) does NOT extend idle_expires_at
    before_rec = await repo.get_session_by_hash(_sha256_hex(cb.raw_session_id))
    assert before_rec is not None
    await asyncio.sleep(0.02)
    await service_worker_a.resolve_session_principal(cb.raw_session_id, extend_idle_activity=False)
    after_poll = await repo.get_session_by_hash(_sha256_hex(cb.raw_session_id))
    assert after_poll is not None and after_poll.idle_expires_at == before_rec.idle_expires_at

    # 6. Human activity (extend_idle_activity=True) extends idle_expires_at
    await service_worker_a.resolve_session_principal(cb.raw_session_id, extend_idle_activity=True)
    after_human = await repo.get_session_by_hash(_sha256_hex(cb.raw_session_id))
    assert after_human is not None and after_human.idle_expires_at > before_rec.idle_expires_at

    # 7. Same-principal permission downgrade changes auth_context_fingerprint immediately
    downgraded_assignments = settings.parse_oidc_access_assignments()
    orig_op = downgraded_assignments[f"entra:{TENANT_ID}:{OPERATOR_OID}"]
    downgraded_assignments[orig_op.subject] = type(orig_op)(
        subject=orig_op.subject,
        access_level="analyst",
        allowed_source_codes=orig_op.allowed_source_codes,
    )
    service_reloaded = AuthService(
        session_repository=repo,
        oidc_client=oidc_client,
        access_assignments=downgraded_assignments,
    )
    p_down = await service_reloaded.resolve_session_principal(
        cb.raw_session_id, extend_idle_activity=False
    )
    assert p_down.can_trigger_sync is False
    assert p_down.auth_context_fingerprint != p_b.auth_context_fingerprint

    # 8. Removing principal from assignments immediately rejects active session (403)
    service_revoked_assign = AuthService(
        session_repository=repo,
        oidc_client=oidc_client,
        access_assignments={},
    )
    with pytest.raises(AnalyticalAuthorizationError):
        await service_revoked_assign.resolve_session_principal(
            cb.raw_session_id, extend_idle_activity=False
        )

    # 9. Session revocation & purge_all_auth_state (restored-session invalidation)
    revoked_count = await service_worker_a.revoke_principal_sessions(
        principal_id=f"entra:{TENANT_ID}:{OPERATOR_OID}"
    )
    assert revoked_count == 1
    with pytest.raises(AnalyticalAuthenticationError):
        await service_worker_b.resolve_session_principal(
            cb.raw_session_id, extend_idle_activity=False
        )

    # Expired session is rejected
    expired_raw = "expired-session-token-1"
    past = datetime.now(UTC) - timedelta(hours=1)
    await repo.create_session(
        AuthSessionRecord(
            session_id_hash=_sha256_hex(expired_raw),
            principal_id=f"entra:{TENANT_ID}:{OPERATOR_OID}",
            issuer=ISSUER_URL,
            display_name=None,
            email=None,
            created_at=past - timedelta(hours=1),
            last_activity_at=past,
            idle_expires_at=past,
            absolute_expires_at=past + timedelta(hours=20),
        )
    )
    with pytest.raises(AnalyticalAuthenticationError):
        await service_worker_a.resolve_session_principal(expired_raw, extend_idle_activity=False)

    purged_sessions, _ = await repo.purge_all_auth_state()
    assert purged_sessions >= 1


def test_http_oidc_endpoints_csrf_unassigned_forged_headers_and_analyst_vs_operator(
    test_db_manager: DatabaseManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end FastAPI TestClient verification of /api/v1/auth/* and protected routes."""
    priv1, pub1 = _generate_rsa_jwk("key-1")
    now = int(time.time())
    state_holder: dict[str, str] = {"oid": ANALYST_OID, "nonce": ""}

    def token_factory(_code: str, _ver: str) -> str:
        return _sign_id_token(
            priv1,
            {
                "iss": ISSUER_URL,
                "aud": CLIENT_ID,
                "sub": f"sub-{state_holder['oid']}",
                "tid": TENANT_ID,
                "oid": state_holder["oid"],
                "nonce": state_holder["nonce"],
                "iat": now - 5,
                "exp": now + 300,
                "name": "Test User",
                "email": "user@example.com",
            },
            kid="key-1",
        )

    settings = _base_oidc_settings(
        postgres_db=os.environ.get("TEST_POSTGRES_DB", "product_intelligence_test"),
    )
    transport = _make_mock_oidc_transport(
        jwks_keys_fn=lambda: [pub1], id_token_factory=token_factory
    )
    oidc_client = AuthlibOidcProviderClient(
        provider_kind="entra",
        issuer_url=ISSUER_URL,
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        redirect_uri=REDIRECT_URI,
        tenant_id=TENANT_ID,
        http_transport=transport,
    )

    monkeypatch.setenv(
        "POSTGRES_DB",
        os.environ.get("TEST_POSTGRES_DB", "product_intelligence_test"),
    )
    get_settings.cache_clear()
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.state.oidc_provider_client = oidc_client

    with TestClient(app, raise_server_exceptions=False) as client:
        # 1. Unauthenticated /api/v1/intelligence/context returns JSON 401 (not 302!)
        r_unauth = client.get("/api/v1/intelligence/context")
        assert r_unauth.status_code == 401
        assert r_unauth.headers.get("cache-control") == "no-store"

        # 2. Forged X-Forwarded-User & machine Bearer token rejected in oidc_session mode
        r_forged = client.get(
            "/api/v1/intelligence/context",
            headers={
                "X-Forwarded-User": f"entra:{TENANT_ID}:{OPERATOR_OID}",
                "X-User-Email": "oscar@example.com",
                "Authorization": "Bearer any-token",
            },
        )
        assert r_forged.status_code == 401

        # 3. /api/v1/auth/me reports unauthenticated cleanly
        r_me0 = client.get("/api/v1/auth/me")
        assert r_me0.status_code == 200
        assert r_me0.json()["authenticated"] is False
        assert r_me0.json()["login_url"] == "/api/v1/auth/login"

        # 4. Login as Analyst -> /auth/me admitted=true, can_trigger_sync=false
        r_login = client.get("/api/v1/auth/login?next=/products", follow_redirects=False)
        assert r_login.status_code == 302
        qs = parse_qs(urlparse(r_login.headers["location"]).query)
        state_holder["oid"] = ANALYST_OID
        state_holder["nonce"] = qs["nonce"][0]

        r_cb = client.get(
            f"/api/v1/auth/callback?code=ok&state={qs['state'][0]}",
            follow_redirects=False,
        )
        assert r_cb.status_code == 302
        assert r_cb.headers["location"] == "/products"

        r_me1 = client.get("/api/v1/auth/me")
        assert r_me1.status_code == 200
        me1 = r_me1.json()
        assert me1["authenticated"] is True
        assert me1["admitted"] is True
        assert me1["access_level"] == "analyst"
        assert me1["can_trigger_sync"] is False
        assert me1["principal_id"] == f"entra:{TENANT_ID}:{ANALYST_OID}"

        # Analyst cannot trigger sync (403)
        r_sync_deny = client.post(
            "/api/v1/sync/trigger",
            json={"dataset_kind": "woocommerce_products", "target_code": "demo_woo"},
            headers={
                "Origin": "http://testserver",
                "X-PIP-Sync-Request": "1",
            },
        )
        assert r_sync_deny.status_code == 403

        # 5. Cross-origin logout rejected (403); valid same-origin logout revokes session
        r_logout_bad = client.post(
            "/api/v1/auth/logout",
            headers={"Origin": "https://evil.example", "X-PIP-Auth-Request": "1"},
        )
        assert r_logout_bad.status_code == 403

        r_logout_ok = client.post(
            "/api/v1/auth/logout",
            headers={"Origin": "http://testserver", "X-PIP-Auth-Request": "1"},
        )
        assert r_logout_ok.status_code == 200
        assert r_logout_ok.json()["logged_out"] is True
        assert client.get("/api/v1/intelligence/context").status_code == 401

        # 6. Unassigned identity -> redirected to /access-denied, admitted=false, 403 on API
        r_login2 = client.get("/api/v1/auth/login", follow_redirects=False)
        qs2 = parse_qs(urlparse(r_login2.headers["location"]).query)
        state_holder["oid"] = UNASSIGNED_OID
        state_holder["nonce"] = qs2["nonce"][0]
        r_cb2 = client.get(
            f"/api/v1/auth/callback?code=unassigned&state={qs2['state'][0]}",
            follow_redirects=False,
        )
        assert r_cb2.status_code == 302
        assert r_cb2.headers["location"] == "/access-denied"
        me2 = client.get("/api/v1/auth/me").json()
        assert me2["authenticated"] is True
        assert me2["admitted"] is False
        assert client.get("/api/v1/intelligence/context").status_code == 403

        # 7. MCP non-escalation clamp unaffected
        mcp_settings = Settings(
            app_env="test",
            auth_mode="token",
            api_auth_tokens_json=json.dumps(
                [
                    {
                        "token": "op-tok",
                        "principal_id": "op-1",
                        "role": "scoped_analyst",
                        "allow_all_scopes": True,
                        "can_trigger_sync": True,
                    }
                ]
            ),
            ai_mcp_auth_token="op-tok",
        )
        mcp_principal = mcp_settings.resolve_mcp_principal()
        assert mcp_principal.can_trigger_sync is False
