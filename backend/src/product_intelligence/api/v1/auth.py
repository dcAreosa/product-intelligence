"""Authentication endpoints: OIDC login, callback, session introspection, and logout."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse

from product_intelligence.api.dependencies import (
    AppSettings,
    get_auth_service,
)
from product_intelligence.api.schemas.auth import AuthLogoutResponse, AuthMeResponse
from product_intelligence.application.auth_service import AuthService
from product_intelligence.domain.auth import (
    AnalyticalAuthenticationError,
    AnalyticalAuthorizationError,
    OidcFlowError,
)

AUTH_REQUEST_HEADER = "X-PIP-Auth-Request"
AUTH_REQUEST_HEADER_VALUE = "1"

router = APIRouter(prefix="/auth", tags=["auth"])


def _enforce_logout_browser_guards(request: Request, settings: AppSettings) -> None:
    """Enforce Host, Origin, and non-simple header CSRF guards on POST /api/v1/auth/logout."""
    allowed_hosts = settings.parsed_sync_trigger_allowed_hosts()
    host_header = (request.headers.get("host") or "").strip().lower()
    if not host_header or host_header not in allowed_hosts:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Request Host is not authorized for authentication state changes.",
        )
    forwarded_host = (request.headers.get("x-forwarded-host") or "").strip().lower()
    if forwarded_host and forwarded_host not in allowed_hosts:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Request X-Forwarded-Host is not authorized.",
        )
    origin = (request.headers.get("origin") or "").strip().rstrip("/").lower()
    allowed_origins = settings.parsed_sync_trigger_allowed_origins()
    if not origin or origin not in allowed_origins:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing or unauthorized Origin for logout.",
        )
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site and sec_fetch_site not in {"same-origin", "none"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-site logout request rejected.",
        )
    custom_hdr = (request.headers.get(AUTH_REQUEST_HEADER) or "").strip()
    if custom_hdr != AUTH_REQUEST_HEADER_VALUE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Required {AUTH_REQUEST_HEADER}: {AUTH_REQUEST_HEADER_VALUE} header is missing."
            ),
        )


@router.get("/login")
async def auth_login(
    settings: AppSettings,
    auth_service: Annotated[AuthService | None, Depends(get_auth_service)],
    next_path: Annotated[str | None, Query(alias="next")] = None,
) -> RedirectResponse:
    """Initiate server-side OIDC Authorization Code + PKCE S256 login flow."""
    if settings.auth_mode != "oidc_session" or auth_service is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="OIDC browser login is not enabled in the current authentication mode.",
        )
    result = await auth_service.start_login(raw_next=next_path)
    response = RedirectResponse(url=result.authorization_url, status_code=status.HTTP_302_FOUND)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.set_cookie(
        key=settings.oidc_flow_cookie_name(),
        value=result.raw_browser_binding,
        max_age=result.flow_ttl_seconds,
        httponly=True,
        secure=settings.oidc_cookie_secure,
        samesite="lax",
        path="/",
    )
    return response


@router.get("/callback")
async def auth_callback(
    request: Request,
    settings: AppSettings,
    auth_service: Annotated[AuthService | None, Depends(get_auth_service)],
    code: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    error: Annotated[str | None, Query()] = None,
) -> RedirectResponse:
    """Complete OIDC callback, verify ID token & browser binding, and issue session cookie."""
    if settings.auth_mode != "oidc_session" or auth_service is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="OIDC callback is not enabled in the current authentication mode.",
        )
    if error:
        # Never reflect provider error descriptions verbatim (sanitized diagnostic only)
        raise OidcFlowError("Identity provider declined authentication.")

    flow_cookie = request.cookies.get(settings.oidc_flow_cookie_name())
    prior_session_cookie = request.cookies.get(settings.oidc_session_cookie_name())
    outcome = await auth_service.complete_callback(
        code=code,
        state=state,
        raw_browser_binding=flow_cookie,
        prior_session_id=prior_session_cookie,
    )

    response = RedirectResponse(url=outcome.return_to, status_code=status.HTTP_302_FOUND)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    # Always clear single-use login-flow binding cookie
    response.delete_cookie(
        key=settings.oidc_flow_cookie_name(),
        path="/",
        secure=settings.oidc_cookie_secure,
        httponly=True,
        samesite="lax",
    )
    if outcome.raw_session_id:
        response.set_cookie(
            key=settings.oidc_session_cookie_name(),
            value=outcome.raw_session_id,
            max_age=settings.oidc_session_max_hours * 3600,
            httponly=True,
            secure=settings.oidc_cookie_secure,
            samesite="lax",
            path="/",
        )
    return response


@router.get("/me", response_model=AuthMeResponse)
async def auth_me(
    request: Request,
    response: Response,
    settings: AppSettings,
    auth_service: Annotated[AuthService | None, Depends(get_auth_service)],
) -> AuthMeResponse:
    """Return current authentication & admission status without extending idle session expiry."""
    response.headers["Cache-Control"] = "no-store"

    if settings.auth_mode == "oidc_session":
        assert auth_service is not None
        raw_cookie = request.cookies.get(settings.oidc_session_cookie_name())
        me = await auth_service.inspect_session(raw_cookie)
        if not me.authenticated:
            return AuthMeResponse(
                authenticated=False,
                admitted=False,
                auth_mode="oidc_session",
                logout_supported=True,
                login_url="/api/v1/auth/login",
            )
        if not me.admitted or me.principal is None:
            return AuthMeResponse(
                authenticated=True,
                admitted=False,
                auth_mode="oidc_session",
                principal_id=me.unassigned_principal_id,
                display_name=me.unassigned_display_name,
                email=me.unassigned_email,
                logout_supported=True,
                login_url="/api/v1/auth/login",
            )
        p = me.principal
        return AuthMeResponse(
            authenticated=True,
            admitted=True,
            auth_mode="oidc_session",
            principal_id=p.principal_id,
            display_name=p.display_name,
            email=p.email,
            role=p.role,
            access_level="operator" if p.can_trigger_sync else "analyst",
            can_trigger_sync=p.can_trigger_sync,
            allowed_source_codes=sorted(p.allowed_source_codes),
            allow_all_scopes=p.allow_all_scopes,
            auth_context_fingerprint=p.auth_context_fingerprint,
            logout_supported=True,
            login_url="/api/v1/auth/login",
        )

    # local_dev or token mode
    try:
        principal = settings.resolve_principal(
            authorization_header=request.headers.get("authorization"),
        )
    except (AnalyticalAuthenticationError, AnalyticalAuthorizationError):
        return AuthMeResponse(
            authenticated=False,
            admitted=False,
            auth_mode="bearer_token" if settings.auth_mode == "token" else "local_dev",
            logout_supported=False,
        )

    return AuthMeResponse(
        authenticated=True,
        admitted=True,
        auth_mode=principal.auth_mode,
        principal_id=principal.principal_id,
        display_name=principal.display_name,
        email=principal.email,
        role=principal.role,
        access_level="operator" if principal.can_trigger_sync else "analyst",
        can_trigger_sync=principal.can_trigger_sync,
        allowed_source_codes=sorted(principal.allowed_source_codes),
        allow_all_scopes=principal.allow_all_scopes,
        auth_context_fingerprint=principal.auth_context_fingerprint,
        logout_supported=False,
    )


@router.post("/logout", response_model=AuthLogoutResponse)
async def auth_logout(
    request: Request,
    response: Response,
    settings: AppSettings,
    auth_service: Annotated[AuthService | None, Depends(get_auth_service)],
) -> AuthLogoutResponse:
    """Revoke server-side browser session and clear cookie (CSRF-guarded)."""
    response.headers["Cache-Control"] = "no-store"
    if settings.auth_mode != "oidc_session" or auth_service is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session logout is not enabled in the current authentication mode.",
        )
    _enforce_logout_browser_guards(request, settings)
    raw_cookie = request.cookies.get(settings.oidc_session_cookie_name())
    _, end_session_url = await auth_service.logout(raw_cookie)
    response.delete_cookie(
        key=settings.oidc_session_cookie_name(),
        path="/",
        secure=settings.oidc_cookie_secure,
        httponly=True,
        samesite="lax",
    )
    return AuthLogoutResponse(logged_out=True, end_session_url=end_session_url)
