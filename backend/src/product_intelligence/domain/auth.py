"""Central caller PrincipalContext and read-only analytical authorization contract."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

AuthMode = Literal["local_dev", "bearer_token", "test_context"]
PrincipalRole = Literal["local_analyst", "scoped_analyst", "admin_readonly"]


class AnalyticalAuthenticationError(PermissionError):
    """Raised when caller credentials are missing or invalid in authenticated mode."""


class AnalyticalAuthorizationError(PermissionError):
    """Raised when an authenticated caller lacks scope for a store, property, or account."""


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
    auth_mode: AuthMode = "local_dev"

    def __post_init__(self) -> None:
        if not self.principal_id.strip():
            raise ValueError("principal_id must not be empty.")
        if not self.read_only:
            raise ValueError("PrincipalContext analytical contract only permits read_only=True.")

    @classmethod
    def default_local_dev(cls) -> PrincipalContext:
        """Build the explicit localhost single-user development context."""
        return cls(
            principal_id="local-dev",
            role="local_analyst",
            allow_all_scopes=True,
            read_only=True,
            auth_mode="local_dev",
        )

    @classmethod
    def full_readonly_for_tests(cls, principal_id: str = "test-suite") -> PrincipalContext:
        """Build an explicit full-scope context for internal automated tests."""
        return cls(
            principal_id=principal_id,
            role="admin_readonly",
            allow_all_scopes=True,
            read_only=True,
            auth_mode="test_context",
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
