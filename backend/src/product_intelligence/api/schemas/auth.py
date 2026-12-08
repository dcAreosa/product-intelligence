"""Pydantic wire schemas for /api/v1/auth/* endpoints."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AuthMeResponse(BaseModel):
    """Non-sensitive authenticated principal and session status for frontend bootstrap."""

    model_config = ConfigDict(extra="forbid")

    authenticated: bool
    admitted: bool
    auth_mode: Literal["local_dev", "bearer_token", "oidc_session", "test_context"]
    principal_id: str | None = None
    display_name: str | None = None
    email: str | None = None
    role: Literal["local_analyst", "scoped_analyst", "admin_readonly"] | None = None
    access_level: Literal["analyst", "operator"] | None = None
    can_trigger_sync: bool = False
    allowed_source_codes: list[str] = Field(default_factory=list)
    allow_all_scopes: bool = False
    auth_context_fingerprint: str | None = None
    logout_supported: bool = False
    login_url: str | None = None


class AuthLogoutResponse(BaseModel):
    """Response confirming server-side session revocation and cookie clearing."""

    model_config = ConfigDict(extra="forbid")

    logged_out: bool
    end_session_url: str | None = None
