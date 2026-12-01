import hmac
import json
from functools import lru_cache
from typing import Literal, Self, cast
from urllib.parse import quote_plus

from pydantic import BaseModel, Field, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from product_intelligence.domain.ai_analyst import (
    DEFAULT_ANALYST_TIMEOUT_SECONDS,
    DEFAULT_MAX_COMPLETION_TOKENS,
    DEFAULT_MAX_CUMULATIVE_EVIDENCE_TOKENS,
    DEFAULT_MAX_EVIDENCE_PAYLOAD_BYTES,
    DEFAULT_MAX_PROMPT_TOKENS,
    DEFAULT_MAX_QUESTION_CHARS,
    DEFAULT_MAX_TOOL_CALLS,
    SYNTHETIC_DEMO_ADS_ACCOUNTS,
    SYNTHETIC_DEMO_GA4_PROPERTIES,
    SYNTHETIC_DEMO_GSC_PROPERTIES,
    SYNTHETIC_DEMO_SOURCE_CODES,
    AiMcpDataExposurePolicy,
    AiProviderKind,
)
from product_intelligence.domain.analytics import PropertyLifecycleStatus
from product_intelligence.domain.auth import (
    AnalyticalAuthenticationError,
    AnalyticalAuthorizationError,
    PrincipalContext,
    PrincipalRole,
)
from product_intelligence.domain.policies import (
    DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS,
    DEFAULT_MAX_COHORT_DAYS,
    DEFAULT_MAX_COMPARISON_DAYS,
    DEFAULT_MAX_OVERVIEW_DAYS,
    AnalyticalWindowPolicy,
)
from product_intelligence.infrastructure.llm import (
    validate_loopback_base_url,
    validate_remote_openai_base_url,
)

_DEV_POSTGRES_PASSWORD = "pi_dev_password_change_me"


def _parse_host_list(raw: str) -> tuple[str, ...]:
    """Parse a comma-separated host string into normalized unique lowercase hostnames."""
    hosts: list[str] = []
    for part in raw.split(","):
        cleaned = part.strip().lower()
        if cleaned and cleaned not in hosts:
            hosts.append(cleaned)
    return tuple(hosts)


def _parse_code_list(raw: str) -> frozenset[str]:
    """Parse a comma-separated identifier list into a deduplicated frozenset."""
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


class ApiAuthTokenSpec(BaseModel):
    """Server-side static bearer token configuration mapping a credential to scopes."""

    token: str = Field(min_length=1)
    principal_id: str = Field(min_length=1)
    role: PrincipalRole = Field(default="scoped_analyst")
    allowed_source_codes: tuple[str, ...] = Field(default=())
    allowed_gsc_properties: tuple[str, ...] = Field(default=())
    allowed_ga4_properties: tuple[str, ...] = Field(default=())
    allowed_ads_accounts: tuple[str, ...] = Field(default=())
    allow_all_scopes: bool = Field(default=False)
    read_only: Literal[True] = Field(default=True)

    @model_validator(mode="after")
    def _reject_blank_values(self) -> Self:
        if not self.token.strip():
            raise ValueError("Configured API auth token must not be blank.")
        if not self.principal_id.strip():
            raise ValueError("Configured principal_id must not be blank.")
        return self

    def __repr__(self) -> str:
        return (
            f"ApiAuthTokenSpec(principal_id={self.principal_id!r}, "
            f"role={self.role!r}, allow_all_scopes={self.allow_all_scopes!r})"
        )


class Settings(BaseSettings):
    """Application configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = Field(default="Product Intelligence Platform")
    app_env: Literal["development", "test", "production"] = Field(default="development")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = Field(default="INFO")
    auth_mode: Literal["local_dev", "token"] = Field(default="local_dev")
    api_auth_tokens_json: str | None = Field(default=None)

    backend_host: str = Field(default="127.0.0.1")
    backend_port: int = Field(default=8000, ge=1, le=65535)

    postgres_host: str = Field(default="127.0.0.1")
    postgres_port: int = Field(default=5432, ge=1, le=65535)
    postgres_db: str = Field(default="product_intelligence")
    postgres_user: str = Field(default="pi_app")
    postgres_password: str = Field(default=_DEV_POSTGRES_PASSWORD)

    woo_zoca_base_url: str | None = Field(default=None)
    woo_zoca_consumer_key: str | None = Field(default=None)
    woo_zoca_consumer_secret: str | None = Field(default=None)
    woo_zoca_canonical_hosts: str = Field(default="zoca.es,www.zoca.es")
    woo_zoca_local_hosts: str = Field(default="zoca-local.ddev.site")
    woo_zoca_media_delivery_host: str | None = Field(default=None)
    woo_digalco_base_url: str | None = Field(default=None)
    woo_digalco_consumer_key: str | None = Field(default=None)
    woo_digalco_consumer_secret: str | None = Field(default=None)
    woo_digalco_canonical_hosts: str = Field(default="digalco.com")
    woo_digalco_local_hosts: str = Field(default="digalco-local.ddev.site")
    woo_digalco_media_delivery_host: str | None = Field(default=None)
    woo_verify_ssl: bool = Field(default=True)
    woo_timeout_seconds: float = Field(default=20.0, gt=0.0)
    woo_per_page: int = Field(default=50, ge=1, le=100)

    def resolve_woo_hosts(self, source: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Return configured (canonical_hosts, local_hosts) for a WooCommerce store key or code."""
        mapping: dict[str, tuple[str, str]] = {
            "zoca": (self.woo_zoca_canonical_hosts, self.woo_zoca_local_hosts),
            "zoca_woocommerce": (self.woo_zoca_canonical_hosts, self.woo_zoca_local_hosts),
            "digalco": (self.woo_digalco_canonical_hosts, self.woo_digalco_local_hosts),
            "digalco_woocommerce": (
                self.woo_digalco_canonical_hosts,
                self.woo_digalco_local_hosts,
            ),
        }
        pair = mapping.get(source.strip().lower())
        if pair is None:
            raise ValueError(f"Unsupported WooCommerce source: {source}")
        return _parse_host_list(pair[0]), _parse_host_list(pair[1])

    def resolve_woo_media_delivery_host(self, source: str) -> str | None:
        """Return optional explicit media_delivery_host configured for a WooCommerce store."""
        mapping: dict[str, str | None] = {
            "zoca": self.woo_zoca_media_delivery_host,
            "zoca_woocommerce": self.woo_zoca_media_delivery_host,
            "digalco": self.woo_digalco_media_delivery_host,
            "digalco_woocommerce": self.woo_digalco_media_delivery_host,
        }
        key = source.strip().lower()
        if key not in mapping:
            raise ValueError(f"Unsupported WooCommerce source: {source}")
        raw = mapping[key]
        if raw is None or not raw.strip():
            return None
        from product_intelligence.domain.products import normalize_media_host

        return normalize_media_host(raw)

    ga4_credentials_path: str | None = Field(default=None)
    ga4_credentials_json: str | None = Field(default=None)
    ga4_timeout_seconds: float = Field(default=30.0, gt=0.0)
    ga4_page_limit: int = Field(default=10000, ge=1, le=100000)
    ga4_zoca_property_id: str | None = Field(default=None)
    ga4_zoca_property_code: str = Field(default="zoca-ga4")
    ga4_zoca_display_name: str = Field(default="Zoca.es GA4")
    ga4_zoca_time_zone: str = Field(default="Europe/Madrid")
    ga4_zoca_currency_code: str = Field(default="EUR")
    ga4_zoca_lifecycle_status: PropertyLifecycleStatus = Field(default="active")
    ga4_zoca_is_preferred: bool = Field(default=True)
    ga4_digalco_property_id: str | None = Field(default=None)
    ga4_digalco_property_code: str = Field(default="digalco-es")
    ga4_digalco_display_name: str = Field(default="Digalco GA4 (ES)")
    ga4_digalco_time_zone: str = Field(default="Europe/Madrid")
    ga4_digalco_currency_code: str = Field(default="EUR")
    ga4_digalco_lifecycle_status: PropertyLifecycleStatus = Field(default="active")
    ga4_digalco_is_preferred: bool = Field(default=True)

    gsc_oauth_client_path: str | None = Field(default=None)
    gsc_oauth_token_path: str | None = Field(default=None)
    gsc_timeout_seconds: float = Field(default=30.0, gt=0.0)

    google_ads_credentials_path: str | None = Field(default=None)
    google_ads_credentials_json: str | None = Field(default=None)
    google_ads_timeout_seconds: float = Field(default=30.0, gt=0.0)
    google_ads_max_retries: int = Field(default=3, ge=0, le=10)
    google_ads_zoca_customer_id: str = Field(default="1234567890")
    google_ads_zoca_login_customer_id: str | None = Field(default=None)
    google_ads_zoca_account_code: str = Field(default="zoca-ads")
    google_ads_zoca_display_name: str = Field(default="Zoca Google Ads")
    google_ads_zoca_time_zone: str = Field(default="Europe/Madrid")
    google_ads_zoca_currency_code: str = Field(default="EUR")
    google_ads_zoca_merchant_id: str = Field(default="100000001")

    analytical_max_overview_days: int = Field(
        default=DEFAULT_MAX_OVERVIEW_DAYS,
        ge=1,
        le=3660,
    )
    analytical_max_comparison_days: int = Field(
        default=DEFAULT_MAX_COMPARISON_DAYS,
        ge=1,
        le=3660,
    )
    analytical_max_cohort_days: int = Field(
        default=DEFAULT_MAX_COHORT_DAYS,
        ge=1,
        le=3660,
    )
    analytical_statement_timeout_ms: int = Field(
        default=DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS,
        ge=1,
        le=300_000,
    )

    ai_analyst_provider: AiProviderKind = Field(default="local_llama_cpp")
    ai_analyst_allow_remote: bool = Field(default=False)
    ai_analyst_allow_real_data_remote: bool = Field(default=False)
    ai_analyst_llm_base_url: str = Field(default="http://127.0.0.1:8081")
    ai_analyst_model_id: str | None = Field(default=None)
    ai_analyst_remote_api_base_url: str = Field(default="https://api.openai.com/v1")
    ai_analyst_remote_api_key: str | None = Field(default=None, repr=False)
    ai_analyst_remote_model_id: str | None = Field(default=None)
    ai_analyst_remote_max_context_tokens: int | None = Field(default=None, ge=1024, le=2_000_000)
    ai_analyst_remote_max_retries: int = Field(default=2, ge=0, le=5)
    ai_analyst_remote_store_responses: bool = Field(default=False)
    ai_analyst_timeout_seconds: float = Field(
        default=DEFAULT_ANALYST_TIMEOUT_SECONDS, gt=0.0, le=300.0
    )
    ai_analyst_max_tool_calls: int = Field(default=DEFAULT_MAX_TOOL_CALLS, ge=1, le=8)
    ai_analyst_max_question_chars: int = Field(default=DEFAULT_MAX_QUESTION_CHARS, ge=1, le=8000)
    ai_analyst_max_evidence_payload_bytes: int = Field(
        default=DEFAULT_MAX_EVIDENCE_PAYLOAD_BYTES, ge=1024, le=32768
    )
    ai_analyst_max_cumulative_evidence_tokens: int = Field(
        default=DEFAULT_MAX_CUMULATIVE_EVIDENCE_TOKENS, ge=500, le=8192
    )
    ai_analyst_max_prompt_tokens: int = Field(default=DEFAULT_MAX_PROMPT_TOKENS, ge=500, le=16384)
    ai_analyst_max_completion_tokens: int = Field(
        default=DEFAULT_MAX_COMPLETION_TOKENS, ge=64, le=4096
    )
    ai_analyst_seed: int = Field(default=42)

    ai_mcp_allow_real_data: bool = Field(default=False)
    ai_mcp_principal_id: str = Field(default="mcp-synthetic-analyst", min_length=1)
    ai_mcp_auth_token: str | None = Field(default=None, repr=False)
    ai_mcp_allowed_source_codes: str = Field(default=",".join(sorted(SYNTHETIC_DEMO_SOURCE_CODES)))
    ai_mcp_allowed_gsc_properties: str = Field(
        default=",".join(sorted(SYNTHETIC_DEMO_GSC_PROPERTIES))
    )
    ai_mcp_allowed_ga4_properties: str = Field(
        default=",".join(sorted(SYNTHETIC_DEMO_GA4_PROPERTIES))
    )
    ai_mcp_allowed_ads_accounts: str = Field(default=",".join(sorted(SYNTHETIC_DEMO_ADS_ACCOUNTS)))

    @model_validator(mode="after")
    def validate_ai_analyst_provider_selection(self) -> Self:
        """Fail closed on remote inference unless explicitly enabled and restrict local hosts."""
        if self.ai_analyst_provider == "local_llama_cpp":
            self.ai_analyst_llm_base_url = validate_loopback_base_url(self.ai_analyst_llm_base_url)
            return self
        if not self.ai_analyst_allow_remote:
            raise ValueError(
                "ai_analyst_provider='remote_api' requires explicit opt-in via "
                "AI_ANALYST_ALLOW_REMOTE=true; no silent local-to-remote fallback is permitted."
            )
        self.ai_analyst_remote_api_base_url = validate_remote_openai_base_url(
            self.ai_analyst_remote_api_base_url
        )
        if not self.ai_analyst_remote_api_key or not self.ai_analyst_remote_api_key.strip():
            raise ValueError(
                "ai_analyst_provider='remote_api' requires explicit server-side "
                "AI_ANALYST_REMOTE_API_KEY configuration."
            )
        if not self.ai_analyst_remote_model_id or not self.ai_analyst_remote_model_id.strip():
            raise ValueError(
                "ai_analyst_provider='remote_api' requires explicit "
                "AI_ANALYST_REMOTE_MODEL_ID configuration."
            )
        if self.ai_analyst_remote_max_context_tokens is None:
            raise ValueError(
                "ai_analyst_provider='remote_api' requires explicit "
                "AI_ANALYST_REMOTE_MAX_CONTEXT_TOKENS capability configuration."
            )
        return self

    def analytical_window_policy(self) -> AnalyticalWindowPolicy:
        """Build the configured bounded analytical reporting window policy."""
        return AnalyticalWindowPolicy(
            max_overview_days=self.analytical_max_overview_days,
            max_comparison_days=self.analytical_max_comparison_days,
            max_cohort_days=self.analytical_max_cohort_days,
        )

    def resolve_google_ads_credentials(self) -> tuple[str | None, str | None]:
        """Return explicit Google Ads credentials or fall back to configured GA4 service account."""
        path = self.google_ads_credentials_path or self.ga4_credentials_path
        raw_json = self.google_ads_credentials_json or self.ga4_credentials_json
        return path, raw_json

    @model_validator(mode="after")
    def reject_placeholder_secrets_in_production(self) -> Self:
        """Fail fast if production boots with empty or placeholder dev credentials."""
        if self.app_env == "production" and (
            not self.postgres_password or self.postgres_password == _DEV_POSTGRES_PASSWORD
        ):
            raise ValueError(
                "POSTGRES_PASSWORD must be overridden in production; "
                "the development placeholder password is not allowed."
            )
        return self

    @model_validator(mode="after")
    def enforce_fail_closed_auth_in_production(self) -> Self:
        """Require explicit token authentication in production and validate configured tokens."""
        tokens = self.parse_api_auth_tokens()
        if self.app_env == "production":
            if self.auth_mode != "token":
                raise ValueError(
                    "AUTH_MODE must be 'token' in production; "
                    "unauthenticated local_dev access is disabled."
                )
            if not tokens:
                raise ValueError(
                    "API_AUTH_TOKENS_JSON must define at least one active token in production."
                )
        return self

    def parse_api_auth_tokens(self) -> tuple[ApiAuthTokenSpec, ...]:
        """Parse and validate static bearer token definitions without logging secrets."""
        if not self.api_auth_tokens_json or not self.api_auth_tokens_json.strip():
            return ()
        try:
            raw: object = json.loads(self.api_auth_tokens_json)
        except json.JSONDecodeError as exc:
            raise ValueError("API_AUTH_TOKENS_JSON must be valid JSON.") from exc
        if not isinstance(raw, list):
            raise ValueError("API_AUTH_TOKENS_JSON must be a JSON array of token definitions.")
        raw_items = cast(list[object], raw)
        try:
            return tuple(ApiAuthTokenSpec.model_validate(item) for item in raw_items)
        except ValidationError as exc:
            raise ValueError("API_AUTH_TOKENS_JSON contains an invalid token entry.") from exc

    def resolve_principal(self, *, authorization_header: str | None) -> PrincipalContext:
        """Resolve a trusted PrincipalContext from server config and Authorization header."""
        if self.auth_mode == "local_dev":
            if self.app_env == "production":
                raise AnalyticalAuthorizationError(
                    "Unauthenticated local_dev mode is disabled in production."
                )
            return PrincipalContext.default_local_dev()

        if not authorization_header:
            raise AnalyticalAuthenticationError("Bearer authentication token is required.")
        scheme, _, raw_token = authorization_header.strip().partition(" ")
        candidate = raw_token.strip()
        if scheme.lower() != "bearer" or not candidate:
            raise AnalyticalAuthenticationError("Invalid Authorization header; expected Bearer.")

        matched: ApiAuthTokenSpec | None = None
        for spec in self.parse_api_auth_tokens():
            if hmac.compare_digest(candidate.encode("utf-8"), spec.token.encode("utf-8")):
                matched = spec
        if matched is None:
            raise AnalyticalAuthenticationError("Invalid Bearer authentication token.")

        return PrincipalContext(
            principal_id=matched.principal_id,
            role=matched.role,
            allowed_source_codes=frozenset(matched.allowed_source_codes),
            allowed_gsc_properties=frozenset(matched.allowed_gsc_properties),
            allowed_ga4_properties=frozenset(matched.allowed_ga4_properties),
            allowed_ads_accounts=frozenset(matched.allowed_ads_accounts),
            allow_all_scopes=matched.allow_all_scopes,
            read_only=matched.read_only,
            auth_mode="bearer_token",
        )

    def mcp_exposure_policy(self) -> AiMcpDataExposurePolicy:
        """Build the fail-closed server-side policy governing MCP commercial data exposure."""
        return AiMcpDataExposurePolicy(allow_real_data=self.ai_mcp_allow_real_data)

    def resolve_mcp_principal(self) -> PrincipalContext:
        """Resolve a strictly read-only, non-escalating PrincipalContext for local MCP."""
        policy = self.mcp_exposure_policy()
        token_configured = bool(self.ai_mcp_auth_token and self.ai_mcp_auth_token.strip())
        if self.auth_mode == "token" or token_configured:
            if not token_configured:
                raise AnalyticalAuthenticationError(
                    "AI_MCP_AUTH_TOKEN is required for MCP when AUTH_MODE=token."
                )
            if not self.parse_api_auth_tokens():
                raise AnalyticalAuthenticationError(
                    "API_AUTH_TOKENS_JSON must define active tokens when AI_MCP_AUTH_TOKEN is set."
                )
            token = (self.ai_mcp_auth_token or "").strip()
            matched: ApiAuthTokenSpec | None = None
            for spec in self.parse_api_auth_tokens():
                if hmac.compare_digest(token.encode("utf-8"), spec.token.encode("utf-8")):
                    matched = spec
            if matched is None:
                raise AnalyticalAuthenticationError("Invalid AI_MCP_AUTH_TOKEN for MCP access.")
            base_principal = PrincipalContext(
                principal_id=matched.principal_id,
                role=matched.role,
                allowed_source_codes=frozenset(matched.allowed_source_codes),
                allowed_gsc_properties=frozenset(matched.allowed_gsc_properties),
                allowed_ga4_properties=frozenset(matched.allowed_ga4_properties),
                allowed_ads_accounts=frozenset(matched.allowed_ads_accounts),
                allow_all_scopes=matched.allow_all_scopes,
                read_only=True,
                auth_mode="bearer_token",
            )
            return policy.clamp_principal(base_principal)

        if self.app_env == "production":
            raise AnalyticalAuthorizationError(
                "Unauthenticated local_dev MCP mode is disabled in production."
            )
        base_principal = PrincipalContext(
            principal_id=self.ai_mcp_principal_id.strip() or "mcp-synthetic-analyst",
            role="scoped_analyst",
            allowed_source_codes=_parse_code_list(self.ai_mcp_allowed_source_codes),
            allowed_gsc_properties=_parse_code_list(self.ai_mcp_allowed_gsc_properties),
            allowed_ga4_properties=_parse_code_list(self.ai_mcp_allowed_ga4_properties),
            allowed_ads_accounts=_parse_code_list(self.ai_mcp_allowed_ads_accounts),
            allow_all_scopes=False,
            read_only=True,
            auth_mode="local_dev",
        )
        return policy.clamp_principal(base_principal)

    @property
    def database_url(self) -> str:
        """Build the SQLAlchemy psycopg3 connection URL."""
        user = quote_plus(self.postgres_user)
        password = quote_plus(self.postgres_password)
        return (
            f"postgresql+psycopg://{user}:{password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()


def validate_test_database_name(db_name: str) -> str:
    """Ensure integration tests only target an explicit test database."""
    cleaned = db_name.strip()
    if not cleaned or "test" not in cleaned.lower() or cleaned == "product_intelligence":
        raise RuntimeError(
            f"Refusing to run integration tests against non-test database {db_name!r}. "
            "Set TEST_POSTGRES_DB to a dedicated test database name containing 'test'."
        )
    return cleaned
