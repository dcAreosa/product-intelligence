"""Read-only OAuth2 installed-app flow, token refresh, and Search Console site listing."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Protocol, cast

import httpx
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow  # type: ignore[import-untyped]

from product_intelligence.domain.gsc_auth import (
    GSC_READONLY_SCOPE,
    GscAccessTokenProvider,
    GscConfigurationError,
    GscSiteEntry,
    GscSitesClient,
    GscTransportError,
)

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_GSC_API_BASE_URL = "https://www.googleapis.com/webmasters/v3"


class _OAuthCredentialsLike(Protocol):
    """Minimal protocol for google.oauth2.credentials.Credentials used in auth/refresh."""

    valid: bool
    expired: bool
    token: str | None
    refresh_token: str | None

    def refresh(self, request: Any) -> None: ...

    def to_json(self, strip: Any = None) -> str: ...


class _OAuthFlowLike(Protocol):
    """Minimal protocol for google_auth_oauthlib.flow.InstalledAppFlow."""

    def run_local_server(
        self,
        *,
        host: str = "localhost",
        bind_addr: str | None = None,
        port: int = 8080,
        authorization_prompt_message: str = ...,
        success_message: str = ...,
        open_browser: bool = True,
        **kwargs: Any,
    ) -> _OAuthCredentialsLike: ...


def _write_secret_file_0600(target_path: Path, content: str) -> None:
    """Atomically write sensitive JSON to target_path with 0600 permissions."""
    parent = target_path.parent
    parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(parent, 0o700)

    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-gsc-", dir=str(parent))
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, target_path)
        os.chmod(target_path, 0o600)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _validate_client_secrets_file(client_path: Path) -> None:
    """Validate that client_secrets_path exists and holds an installed/web OAuth client."""
    if not client_path.is_file():
        raise GscConfigurationError(
            f"GSC OAuth client secrets file does not exist: {client_path.name}."
        )
    try:
        raw: object = json.loads(client_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GscConfigurationError(
            f"GSC OAuth client secrets file {client_path.name} is not valid JSON."
        ) from exc

    if not isinstance(raw, dict):
        raise GscConfigurationError("GSC OAuth client secrets root must be a JSON object.")

    raw_dict = cast(dict[str, object], raw)
    client_block = raw_dict.get("installed") or raw_dict.get("web")
    if not isinstance(client_block, dict):
        raise GscConfigurationError(
            "GSC OAuth client secrets must contain an 'installed' or 'web' configuration object."
        )
    block_dict = cast(dict[str, object], client_block)
    client_id = block_dict.get("client_id")
    client_secret = block_dict.get("client_secret")
    if (
        not isinstance(client_id, str)
        or not client_id.strip()
        or not isinstance(client_secret, str)
        or not client_secret.strip()
    ):
        raise GscConfigurationError(
            "GSC OAuth client secrets is missing non-empty 'client_id' or 'client_secret'."
        )


def _default_flow_factory(client_path: Path, scopes: list[str]) -> _OAuthFlowLike:
    flow_cls = cast(Any, InstalledAppFlow)
    return cast(_OAuthFlowLike, flow_cls.from_client_secrets_file(str(client_path), scopes=scopes))


def _default_credentials_loader(token_path: Path, scopes: list[str]) -> _OAuthCredentialsLike:
    creds_cls = cast(Any, Credentials)
    return cast(
        _OAuthCredentialsLike,
        creds_cls.from_authorized_user_file(str(token_path), scopes=scopes),
    )


class InstalledAppGscTokenProvider(GscAccessTokenProvider):
    """Manage interactive desktop OAuth2 authorization and refresh for GSC webmasters.readonly."""

    def __init__(
        self,
        *,
        client_secrets_path: str | None,
        token_path: str | None,
        flow_factory: Callable[[Path, list[str]], _OAuthFlowLike] = _default_flow_factory,
        credentials_loader: Callable[
            [Path, list[str]], _OAuthCredentialsLike
        ] = _default_credentials_loader,
        request_factory: Callable[[], Any] = GoogleAuthRequest,
    ) -> None:
        self._client_secrets_path = client_secrets_path.strip() if client_secrets_path else None
        self._token_path = token_path.strip() if token_path else None
        self._flow_factory = flow_factory
        self._credentials_loader = credentials_loader
        self._request_factory = request_factory

    def _require_token_path(self) -> Path:
        if not self._token_path:
            raise GscConfigurationError(
                "GSC_OAUTH_TOKEN_PATH is not configured. Provide a writable token file path."
            )
        return Path(self._token_path)

    def _require_client_secrets_path(self) -> Path:
        if not self._client_secrets_path:
            raise GscConfigurationError(
                "GSC_OAUTH_CLIENT_PATH is not configured. Provide the OAuth client JSON path."
            )
        path = Path(self._client_secrets_path)
        _validate_client_secrets_file(path)
        return path

    def authorize_interactive(
        self,
        *,
        host: str = "localhost",
        port: int = 0,
        open_browser: bool = False,
    ) -> Path:
        """Run Google's installed-app localhost OAuth flow and persist token with 0600 mode."""
        client_path = self._require_client_secrets_path()
        token_path = self._require_token_path()

        try:
            flow = self._flow_factory(client_path, [GSC_READONLY_SCOPE])
            creds = flow.run_local_server(
                host=host,
                port=port,
                open_browser=open_browser,
                authorization_prompt_message=(
                    "Open this URL in your browser to authorize Google Search Console "
                    "(read-only):\n{url}\n"
                ),
                success_message=(
                    "Google Search Console authorization complete. You may close this tab."
                ),
                access_type="offline",
                prompt="consent",
            )
        except GscConfigurationError:
            raise
        except Exception as exc:
            raise GscTransportError(
                f"GSC interactive OAuth authorization failed ({type(exc).__name__})."
            ) from exc

        token_str = getattr(creds, "token", None)
        if not isinstance(token_str, str) or not token_str:
            raise GscTransportError("GSC OAuth authorization completed without an access token.")

        _write_secret_file_0600(token_path, creds.to_json())
        return token_path

    def get_access_token(self) -> str:
        """Load stored user credentials, refresh if expired, and return an access token."""
        token_path = self._require_token_path()
        if not token_path.is_file():
            raise GscConfigurationError(
                f"GSC OAuth token file does not exist: {token_path.name}. "
                "Run 'gsc-auth' first to authorize access."
            )

        try:
            creds = self._credentials_loader(token_path, [GSC_READONLY_SCOPE])
        except (OSError, ValueError, GoogleAuthError) as exc:
            raise GscConfigurationError(
                f"Failed to load GSC OAuth token file {token_path.name}: {type(exc).__name__}."
            ) from exc

        if not creds.valid or not creds.token:
            if not creds.refresh_token:
                raise GscConfigurationError(
                    "Stored GSC OAuth token is expired or invalid and has no refresh_token. "
                    "Re-run 'gsc-auth' to authorize access."
                )
            try:
                creds.refresh(self._request_factory())
            except GoogleAuthError as exc:
                raise GscTransportError(
                    f"Failed to refresh GSC OAuth2 access token: {type(exc).__name__}."
                ) from exc
            _write_secret_file_0600(token_path, creds.to_json())

        token = creds.token
        if not isinstance(token, str) or not token:
            raise GscTransportError("GSC OAuth2 token refresh returned an empty access token.")
        return token


class HttpxGscSitesClient(GscSitesClient):
    """Async httpx client for GET /webmasters/v3/sites."""

    def __init__(
        self,
        *,
        token_provider: GscAccessTokenProvider,
        base_url: str = _GSC_API_BASE_URL,
        timeout_seconds: float = 30.0,
        max_retries: int = 3,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._token_provider = token_provider
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._max_retries = max(0, max_retries)
        self._transport = transport
        self._sleep_fn = sleep_fn

    async def list_sites(self) -> tuple[GscSiteEntry, ...]:
        """Query GET /webmasters/v3/sites and return accessible properties."""
        url = f"{self._base_url}/sites"
        last_error = "unknown error"

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self._timeout_seconds),
            transport=self._transport,
        ) as client:
            for attempt in range(self._max_retries + 1):
                token = self._token_provider.get_access_token()
                headers = {"Authorization": f"Bearer {token}"}
                try:
                    response = await client.get(url, headers=headers)
                except httpx.TimeoutException as exc:
                    last_error = f"request timed out after {self._timeout_seconds}s"
                    if attempt < self._max_retries:
                        await self._sleep_fn(min(2.0**attempt, 8.0))
                        continue
                    raise GscTransportError(f"GSC sites request failed ({last_error}).") from exc
                except httpx.RequestError as exc:
                    last_error = f"network transport error ({type(exc).__name__})"
                    if attempt < self._max_retries:
                        await self._sleep_fn(min(2.0**attempt, 8.0))
                        continue
                    raise GscTransportError(f"GSC sites request failed ({last_error}).") from exc

                if response.status_code in _RETRYABLE_STATUS_CODES:
                    last_error = f"HTTP {response.status_code}"
                    if attempt < self._max_retries:
                        delay = parse_retry_after(response.headers.get("Retry-After"), attempt)
                        await self._sleep_fn(delay)
                        continue
                    raise GscTransportError(
                        f"GSC sites API returned retryable error HTTP {response.status_code} "
                        f"after {self._max_retries + 1} attempts."
                    )

                if response.status_code >= 400:
                    detail = extract_api_error_message(response)
                    raise GscTransportError(
                        f"GSC sites API returned HTTP {response.status_code}: {detail}"
                    )

                try:
                    data: object = response.json()
                except ValueError as exc:
                    raise GscTransportError("GSC sites API returned invalid JSON.") from exc

                if not isinstance(data, dict):
                    raise GscTransportError("GSC sites API response root must be a JSON object.")

                data_dict = cast(dict[str, object], data)
                raw_entries = data_dict.get("siteEntry")
                if raw_entries is None:
                    return ()
                if not isinstance(raw_entries, list):
                    raise GscTransportError("GSC sites API 'siteEntry' field must be a list.")

                entries: list[GscSiteEntry] = []
                for item in cast(list[object], raw_entries):
                    if not isinstance(item, dict):
                        continue
                    item_dict = cast(dict[str, object], item)
                    site_url = item_dict.get("siteUrl")
                    permission_level = item_dict.get("permissionLevel")
                    if isinstance(site_url, str) and site_url.strip():
                        entries.append(
                            GscSiteEntry(
                                site_url=site_url.strip(),
                                permission_level=(
                                    permission_level.strip()
                                    if isinstance(permission_level, str)
                                    and permission_level.strip()
                                    else "unknown"
                                ),
                            )
                        )
                return tuple(entries)

        raise GscTransportError(f"GSC sites request failed ({last_error}).")


def parse_retry_after(header_value: str | None, attempt: int) -> float:
    if header_value:
        try:
            parsed = float(header_value)
            if parsed >= 0:
                return min(parsed, 30.0)
        except ValueError:
            pass
    return min(2.0**attempt, 8.0)


def extract_api_error_message(response: httpx.Response) -> str:
    try:
        payload: object = response.json()
    except ValueError:
        return response.text[:200] if response.text else "HTTP error"
    if isinstance(payload, dict):
        payload_dict = cast(dict[str, object], payload)
        err = payload_dict.get("error")
        if isinstance(err, dict):
            err_dict = cast(dict[str, object], err)
            msg = err_dict.get("message")
            if isinstance(msg, str) and msg.strip():
                return msg.strip()
    return response.text[:200] if response.text else "HTTP error"
