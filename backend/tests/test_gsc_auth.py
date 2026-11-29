"""Focused mocked tests for GSC OAuth2 desktop authorization, token refresh, and site listing."""

from __future__ import annotations

import json
import stat
from pathlib import Path
from typing import Any

import httpx
import pytest
from google.auth.exceptions import RefreshError

from product_intelligence.domain.gsc_auth import (
    GSC_READONLY_SCOPE,
    GscConfigurationError,
    GscOAuthConfig,
    GscSiteEntry,
    GscTransportError,
)
from product_intelligence.infrastructure.gsc.auth import (
    HttpxGscSitesClient,
    InstalledAppGscTokenProvider,
)


class _FakeCredentials:
    def __init__(
        self,
        *,
        token: str | None = "fake-access-token",
        refresh_token: str | None = "fake-refresh-token",
        valid: bool = True,
        expired: bool = False,
        refresh_error: Exception | None = None,
    ) -> None:
        self.token = token
        self.refresh_token = refresh_token
        self.valid = valid
        self.expired = expired
        self._refresh_error = refresh_error
        self.refresh_calls = 0

    def refresh(self, request: Any) -> None:
        self.refresh_calls += 1
        if self._refresh_error is not None:
            raise self._refresh_error
        self.token = "refreshed-access-token"
        self.valid = True
        self.expired = False

    def to_json(self, strip: Any = None) -> str:
        return json.dumps(
            {
                "token": self.token,
                "refresh_token": self.refresh_token,
                "scopes": [GSC_READONLY_SCOPE],
            }
        )


class _FakeFlow:
    def __init__(self, creds: _FakeCredentials) -> None:
        self._creds = creds
        self.calls: list[dict[str, Any]] = []

    def run_local_server(self, **kwargs: Any) -> _FakeCredentials:
        self.calls.append(kwargs)
        return self._creds


def _write_valid_client_secrets(path: Path) -> Path:
    path.write_text(
        json.dumps(
            {
                "installed": {
                    "client_id": "test-client-id.apps.googleusercontent.com",
                    "client_secret": "test-client-secret-value",
                    "redirect_uris": ["http://localhost"],
                }
            }
        ),
        encoding="utf-8",
    )
    return path


def test_gsc_oauth_config_redacts_paths_in_repr_and_summary() -> None:
    cfg = GscOAuthConfig(
        client_secrets_path="/secret/path/oauth-client.json",
        token_path="/secret/path/gsc-token.json",
    )
    assert "oauth-client.json" not in repr(cfg)
    assert "gsc-token.json" not in repr(cfg)
    assert "[REDACTED]" in repr(cfg)
    summary = cfg.redacted_summary()
    assert summary["has_client_secrets_path"] is True
    assert summary["has_token_path"] is True
    assert summary["scope"] == GSC_READONLY_SCOPE


def test_authorize_interactive_saves_token_with_0600_and_readonly_scope(tmp_path: Path) -> None:
    client_path = _write_valid_client_secrets(tmp_path / "oauth-client.json")
    token_path = tmp_path / "nested" / "gsc-token.json"

    fake_creds = _FakeCredentials(token="auth-access-token", refresh_token="auth-refresh-token")
    fake_flow = _FakeFlow(fake_creds)
    captured_scopes: list[list[str]] = []

    def _flow_factory(path: Path, scopes: list[str]) -> _FakeFlow:
        assert path == client_path
        captured_scopes.append(scopes)
        return fake_flow

    provider = InstalledAppGscTokenProvider(
        client_secrets_path=str(client_path),
        token_path=str(token_path),
        flow_factory=_flow_factory,
    )

    saved = provider.authorize_interactive(host="localhost", port=0, open_browser=False)
    assert saved == token_path
    assert token_path.is_file()
    assert stat.S_IMODE(token_path.stat().st_mode) == 0o600
    assert captured_scopes == [[GSC_READONLY_SCOPE]]
    assert len(fake_flow.calls) == 1
    assert fake_flow.calls[0]["access_type"] == "offline"
    assert fake_flow.calls[0]["prompt"] == "consent"
    assert fake_flow.calls[0]["open_browser"] is False


def test_get_access_token_refreshes_expired_token_and_rewrites_0600(tmp_path: Path) -> None:
    token_path = tmp_path / "gsc-token.json"
    token_path.write_text("{}", encoding="utf-8")

    expired_creds = _FakeCredentials(
        token="stale-token",
        refresh_token="valid-refresh-token",
        valid=False,
        expired=True,
    )

    provider = InstalledAppGscTokenProvider(
        client_secrets_path=None,
        token_path=str(token_path),
        credentials_loader=lambda path, scopes: expired_creds,
        request_factory=lambda: object(),
    )

    token = provider.get_access_token()
    assert token == "refreshed-access-token"
    assert expired_creds.refresh_calls == 1
    assert stat.S_IMODE(token_path.stat().st_mode) == 0o600
    saved_payload = json.loads(token_path.read_text(encoding="utf-8"))
    assert saved_payload["token"] == "refreshed-access-token"


def test_invalid_or_missing_credentials_raise_safe_errors(tmp_path: Path) -> None:
    missing_client = tmp_path / "missing-client.json"
    token_path = tmp_path / "gsc-token.json"

    provider_missing_client = InstalledAppGscTokenProvider(
        client_secrets_path=str(missing_client),
        token_path=str(token_path),
    )
    with pytest.raises(GscConfigurationError, match="does not exist"):
        provider_missing_client.authorize_interactive()

    bad_client = tmp_path / "bad-client.json"
    bad_client.write_text(json.dumps({"installed": {"client_id": "x"}}), encoding="utf-8")
    provider_bad_client = InstalledAppGscTokenProvider(
        client_secrets_path=str(bad_client),
        token_path=str(token_path),
    )
    with pytest.raises(GscConfigurationError, match="client_secret"):
        provider_bad_client.authorize_interactive()

    # Missing token file
    with pytest.raises(GscConfigurationError, match="gsc-auth"):
        provider_bad_client.get_access_token()

    # Expired token without refresh_token
    token_path.write_text("{}", encoding="utf-8")
    no_refresh_creds = _FakeCredentials(
        token="stale-secret-token",
        refresh_token=None,
        valid=False,
        expired=True,
    )
    provider_no_refresh = InstalledAppGscTokenProvider(
        client_secrets_path=None,
        token_path=str(token_path),
        credentials_loader=lambda path, scopes: no_refresh_creds,
    )
    with pytest.raises(GscConfigurationError, match="refresh_token"):
        provider_no_refresh.get_access_token()

    # GoogleAuthError during refresh should not leak secret token
    failing_creds = _FakeCredentials(
        token="stale-secret-token",
        refresh_token="super-secret-refresh-token",
        valid=False,
        expired=True,
        refresh_error=RefreshError("invalid_grant"),
    )
    provider_refresh_fail = InstalledAppGscTokenProvider(
        client_secrets_path=None,
        token_path=str(token_path),
        credentials_loader=lambda path, scopes: failing_creds,
        request_factory=lambda: object(),
    )
    with pytest.raises(GscTransportError) as exc_info:
        provider_refresh_fail.get_access_token()
    assert "super-secret-refresh-token" not in str(exc_info.value)


@pytest.mark.asyncio
async def test_list_sites_returns_entries_and_handles_http_errors() -> None:
    class _StaticTokenProvider:
        def get_access_token(self) -> str:
            return "bearer-test-token"

    def _ok_handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert str(request.url) == "https://www.googleapis.com/webmasters/v3/sites"
        assert request.headers["Authorization"] == "Bearer bearer-test-token"
        return httpx.Response(
            200,
            json={
                "siteEntry": [
                    {"siteUrl": "sc-domain:zoca.es", "permissionLevel": "siteRestrictedUser"},
                    {"siteUrl": "https://www.zoca.es/", "permissionLevel": "siteOwner"},
                ]
            },
        )

    client = HttpxGscSitesClient(
        token_provider=_StaticTokenProvider(),
        transport=httpx.MockTransport(_ok_handler),
    )
    sites = await client.list_sites()
    assert sites == (
        GscSiteEntry(site_url="sc-domain:zoca.es", permission_level="siteRestrictedUser"),
        GscSiteEntry(site_url="https://www.zoca.es/", permission_level="siteOwner"),
    )

    def _forbidden_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"message": "Insufficient Permission"}})

    err_client = HttpxGscSitesClient(
        token_provider=_StaticTokenProvider(),
        transport=httpx.MockTransport(_forbidden_handler),
        max_retries=0,
    )
    with pytest.raises(GscTransportError, match="HTTP 403: Insufficient Permission"):
        await err_client.list_sites()
