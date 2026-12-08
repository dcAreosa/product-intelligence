import hmac
import json
from functools import lru_cache
from typing import Literal, Self, cast
from urllib.parse import quote_plus

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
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
from product_intelligence.domain.analytics import (
    AnalyticsValidationError,
    Ga4ItemClassificationConfig,
    Ga4ItemClassificationRule,
    Ga4ParentSkuSource,
    PropertyLifecycleStatus,
)
from product_intelligence.domain.auth import (
    AccessLevel,
    AnalyticalAuthenticationError,
    AnalyticalAuthorizationError,
    OidcAccessAssignment,
    OidcProviderKind,
    PrincipalContext,
    PrincipalRole,
    compute_auth_context_fingerprint,
)
from product_intelligence.domain.categories import PriceTaxBasis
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
    can_trigger_sync: bool = Field(default=False)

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
            f"role={self.role!r}, allow_all_scopes={self.allow_all_scopes!r}, "
            f"can_trigger_sync={self.can_trigger_sync!r})"
        )


class OidcAccessAssignmentSpec(BaseModel):
    """Explicit server-side OIDC admission and scope assignment specification."""

    model_config = ConfigDict(extra="forbid")

    subject: str = Field(min_length=1, max_length=128)
    access_level: AccessLevel
    allowed_source_codes: tuple[str, ...] = Field(min_length=1)
    allowed_gsc_properties: tuple[str, ...] = Field(default=())
    allowed_ga4_properties: tuple[str, ...] = Field(default=())
    allowed_ads_accounts: tuple[str, ...] = Field(default=())
    can_trigger_sync: bool | None = Field(default=None)

    @model_validator(mode="after")
    def _validate_assignment(self) -> Self:
        subj = self.subject.strip()
        if not subj:
            raise ValueError("OIDC assignment subject must not be blank.")
        if "@" in subj and not subj.startswith(("entra:", "oidc:")):
            raise ValueError(
                "OIDC assignment subject must be a stable canonical identifier "
                "(entra:<tid>:<oid> or oidc:<issuer_hash>:<sub>), not an email address."
            )
        if not subj.startswith(("entra:", "oidc:")):
            raise ValueError(
                "OIDC assignment subject must use canonical prefix 'entra:' or 'oidc:'."
            )
        expected_sync = self.access_level == "operator"
        if self.can_trigger_sync is not None and self.can_trigger_sync != expected_sync:
            raise ValueError(
                f"Contradictory assignment for '{subj}': access_level='{self.access_level}' "
                f"conflicts with can_trigger_sync={self.can_trigger_sync}."
            )
        for code_list, label in (
            (self.allowed_source_codes, "allowed_source_codes"),
            (self.allowed_gsc_properties, "allowed_gsc_properties"),
            (self.allowed_ga4_properties, "allowed_ga4_properties"),
            (self.allowed_ads_accounts, "allowed_ads_accounts"),
        ):
            if any(not c.strip() for c in code_list):
                raise ValueError(f"OIDC assignment '{subj}' contains blank value in {label}.")
        return self


class Ga4ItemClassificationRuleSpec(BaseModel):
    """Server-side property-scoped GA4 item classification rule specification."""

    model_config = ConfigDict(extra="forbid")

    property_code: str = Field(min_length=1, max_length=64)
    rule_name: str = Field(min_length=1, max_length=64)
    classification: Literal["supplementary_addon"] = Field(default="supplementary_addon")
    item_id_pattern: str = Field(min_length=2, max_length=128)
    label: str = Field(min_length=1, max_length=128)
    provenance: str = Field(min_length=1, max_length=255)
    parent_sku_source: Ga4ParentSkuSource = Field(default="none")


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
    auth_mode: Literal["local_dev", "token", "oidc_session"] = Field(default="local_dev")
    api_auth_tokens_json: str | None = Field(default=None)
    allow_local_dev_sync_trigger: bool = Field(default=False)
    oidc_provider_kind: OidcProviderKind = Field(default="entra")
    oidc_issuer_url: str | None = Field(default=None)
    oidc_discovery_url: str | None = Field(default=None)
    oidc_tenant_id: str | None = Field(default=None)
    oidc_client_id: str | None = Field(default=None)
    oidc_client_secret: str | None = Field(default=None, repr=False)
    oidc_redirect_uri: str | None = Field(default=None)
    oidc_jwks_cache_ttl_seconds: int = Field(default=900, ge=30, le=86400)
    oidc_timeout_seconds: float = Field(default=10.0, gt=0.0, le=60.0)
    oidc_allow_insecure_http_for_tests: bool = Field(default=False)
    oidc_session_idle_minutes: int = Field(default=480, ge=5, le=1440)
    oidc_session_max_hours: int = Field(default=24, ge=1, le=168)
    oidc_activity_touch_interval_seconds: int = Field(default=300, ge=10, le=3600)
    oidc_flow_ttl_seconds: int = Field(default=300, ge=30, le=900)
    oidc_cookie_secure: bool = Field(default=True)
    oidc_access_assignments_json: str | None = Field(default=None, repr=False)
    sync_trigger_allowed_origins: str = Field(
        default="http://127.0.0.1:5183,http://localhost:5183,http://127.0.0.1:5173,http://localhost:5173"
    )
    sync_trigger_allowed_hosts: str = Field(
        default=(
            "127.0.0.1:5183,localhost:5183,127.0.0.1:8010,localhost:8010,"
            "127.0.0.1:8000,localhost:8000,backend:8000,testserver"
        )
    )
    sync_trigger_rate_limit_max_requests: int = Field(default=10, ge=1, le=120)
    sync_trigger_rate_limit_window_seconds: int = Field(default=60, ge=10, le=3600)
    sync_worker_runtime_heartbeat_seconds: int = Field(default=30, ge=5, le=300)
    sync_worker_stale_seconds: int = Field(default=90, ge=15, le=900)
    app_revision: str | None = Field(default=None)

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
    woo_zoca_price_tax_basis: PriceTaxBasis | None = Field(default=None)
    woo_digalco_base_url: str | None = Field(default=None)
    woo_digalco_consumer_key: str | None = Field(default=None)
    woo_digalco_consumer_secret: str | None = Field(default=None)
    woo_digalco_canonical_hosts: str = Field(default="digalco.com")
    woo_digalco_local_hosts: str = Field(default="digalco-local.ddev.site")
    woo_digalco_media_delivery_host: str | None = Field(default=None)
    woo_digalco_price_tax_basis: PriceTaxBasis | None = Field(default=None)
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

    def resolve_woo_price_tax_basis(self, source: str) -> tuple[PriceTaxBasis | None, str | None]:
        """Return optional explicit (price_tax_basis, provenance) fallback for a store."""
        mapping: dict[str, tuple[PriceTaxBasis | None, str]] = {
            "zoca": (self.woo_zoca_price_tax_basis, "explicit_config:WOO_ZOCA_PRICE_TAX_BASIS"),
            "zoca_woocommerce": (
                self.woo_zoca_price_tax_basis,
                "explicit_config:WOO_ZOCA_PRICE_TAX_BASIS",
            ),
            "digalco": (
                self.woo_digalco_price_tax_basis,
                "explicit_config:WOO_DIGALCO_PRICE_TAX_BASIS",
            ),
            "digalco_woocommerce": (
                self.woo_digalco_price_tax_basis,
                "explicit_config:WOO_DIGALCO_PRICE_TAX_BASIS",
            ),
        }
        key = source.strip().lower()
        if key not in mapping:
            raise ValueError(f"Unsupported WooCommerce source: {source}")
        basis, env_label = mapping[key]
        if basis is None:
            return None, None
        return basis, env_label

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
    ga4_item_classification_rules_json: str | None = Field(default=None, repr=False)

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

    @model_validator(mode="after")
    def validate_ga4_item_classification_rules(self) -> Self:
        """Fail fast on invalid GA4 item classification rule JSON or patterns."""
        self.parse_ga4_item_classification_config()
        return self

    def parse_ga4_item_classification_config(self) -> Ga4ItemClassificationConfig:
        """Parse and validate property-scoped GA4 item classification rules."""
        if (
            not self.ga4_item_classification_rules_json
            or not self.ga4_item_classification_rules_json.strip()
        ):
            return Ga4ItemClassificationConfig.empty()
        try:
            raw: object = json.loads(self.ga4_item_classification_rules_json)
        except json.JSONDecodeError as exc:
            raise ValueError("GA4_ITEM_CLASSIFICATION_RULES_JSON must be valid JSON.") from exc
        if not isinstance(raw, list):
            raise ValueError(
                "GA4_ITEM_CLASSIFICATION_RULES_JSON must be a JSON array of rule definitions."
            )
        raw_items = cast(list[object], raw)
        rules: list[Ga4ItemClassificationRule] = []
        for item in raw_items:
            try:
                spec = Ga4ItemClassificationRuleSpec.model_validate(item)
                rules.append(
                    Ga4ItemClassificationRule(
                        property_code=spec.property_code.strip(),
                        rule_name=spec.rule_name.strip(),
                        classification=spec.classification,
                        item_id_pattern=spec.item_id_pattern.strip(),
                        label=spec.label.strip(),
                        provenance=spec.provenance.strip(),
                        parent_sku_source=spec.parent_sku_source,
                    )
                )
            except (ValidationError, AnalyticsValidationError) as exc:
                raise ValueError(
                    f"GA4_ITEM_CLASSIFICATION_RULES_JSON contains an invalid rule: {exc}"
                ) from exc
        try:
            return Ga4ItemClassificationConfig.from_rules(rules)
        except AnalyticsValidationError as exc:
            raise ValueError(str(exc)) from exc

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
        """Require explicit token or OIDC authentication in production and validate configs."""
        tokens = self.parse_api_auth_tokens()
        assignments = self.parse_oidc_access_assignments()

        if self.app_env == "production":
            if self.auth_mode == "local_dev":
                raise ValueError(
                    "AUTH_MODE must be 'token' or 'oidc_session' in production; "
                    "unauthenticated local_dev access is disabled."
                )
            if self.auth_mode == "token" and not tokens:
                raise ValueError(
                    "API_AUTH_TOKENS_JSON must define at least one active token in production."
                )
            if self.oidc_allow_insecure_http_for_tests:
                raise ValueError(
                    "OIDC_ALLOW_INSECURE_HTTP_FOR_TESTS is strictly forbidden in production."
                )

        if self.auth_mode == "oidc_session":
            if self.oidc_session_idle_minutes > self.oidc_session_max_hours * 60:
                raise ValueError(
                    "OIDC_SESSION_IDLE_MINUTES cannot exceed OIDC_SESSION_MAX_HOURS * 60."
                )
            if self.app_env == "production" and not self.oidc_cookie_secure:
                raise ValueError(
                    "OIDC_COOKIE_SECURE must be true in production for __Host- Secure cookies."
                )
            for field_name, val in (
                ("OIDC_ISSUER_URL", self.oidc_issuer_url),
                ("OIDC_CLIENT_ID", self.oidc_client_id),
                ("OIDC_CLIENT_SECRET", self.oidc_client_secret),
                ("OIDC_REDIRECT_URI", self.oidc_redirect_uri),
            ):
                if not val or not val.strip():
                    raise ValueError(f"{field_name} is required when AUTH_MODE=oidc_session.")
            if self.oidc_provider_kind == "entra" and (
                not self.oidc_tenant_id or not self.oidc_tenant_id.strip()
            ):
                raise ValueError(
                    "OIDC_TENANT_ID is required when AUTH_MODE=oidc_session "
                    "and OIDC_PROVIDER_KIND=entra."
                )
            allow_http = self.oidc_allow_insecure_http_for_tests and self.app_env != "production"
            for url_name, url_val in (
                ("OIDC_ISSUER_URL", self.oidc_issuer_url),
                ("OIDC_DISCOVERY_URL", self.oidc_discovery_url),
                ("OIDC_REDIRECT_URI", self.oidc_redirect_uri),
            ):
                if url_val and url_val.strip():
                    lowered = url_val.strip().lower()
                    if not (
                        lowered.startswith("https://")
                        or (allow_http and lowered.startswith("http://"))
                    ):
                        raise ValueError(
                            f"{url_name} must use https:// "
                            "(insecure http:// allowed only in non-production tests)."
                        )
            if self.app_env == "production" and not assignments:
                raise ValueError(
                    "OIDC_ACCESS_ASSIGNMENTS_JSON must define at least one admitted "
                    "principal in production."
                )
        return self

    def parse_oidc_access_assignments(self) -> dict[str, OidcAccessAssignment]:
        """Parse and validate explicit OIDC access assignments (rejects duplicates/conflicts)."""
        if not self.oidc_access_assignments_json or not self.oidc_access_assignments_json.strip():
            return {}
        try:
            raw: object = json.loads(self.oidc_access_assignments_json)
        except json.JSONDecodeError as exc:
            raise ValueError("OIDC_ACCESS_ASSIGNMENTS_JSON must be valid JSON.") from exc
        if not isinstance(raw, list):
            raise ValueError("OIDC_ACCESS_ASSIGNMENTS_JSON must be a JSON array of assignments.")
        raw_items = cast(list[object], raw)
        assignments: dict[str, OidcAccessAssignment] = {}
        for item in raw_items:
            try:
                spec = OidcAccessAssignmentSpec.model_validate(item)
            except ValidationError as exc:
                raise ValueError(
                    f"OIDC_ACCESS_ASSIGNMENTS_JSON contains an invalid entry: {exc}"
                ) from exc
            canonical_key = spec.subject.strip()
            if canonical_key.startswith("entra:"):
                canonical_key = canonical_key.lower()
            if canonical_key in assignments:
                raise ValueError(
                    f"Duplicate OIDC_ACCESS_ASSIGNMENTS_JSON entry for subject '{canonical_key}'."
                )
            assignments[canonical_key] = OidcAccessAssignment(
                subject=canonical_key,
                access_level=spec.access_level,
                allowed_source_codes=frozenset(c.strip() for c in spec.allowed_source_codes),
                allowed_gsc_properties=frozenset(c.strip() for c in spec.allowed_gsc_properties),
                allowed_ga4_properties=frozenset(c.strip() for c in spec.allowed_ga4_properties),
                allowed_ads_accounts=frozenset(c.strip() for c in spec.allowed_ads_accounts),
            )
        return assignments

    def oidc_session_cookie_name(self) -> str:
        """Return __Host- prefixed cookie name when Secure cookies are active."""
        return "__Host-pip_session" if self.oidc_cookie_secure else "pip_session"

    def oidc_flow_cookie_name(self) -> str:
        """Return __Host- prefixed short-lived login-flow binding cookie name."""
        return "__Host-pip_oidc_flow" if self.oidc_cookie_secure else "pip_oidc_flow"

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

    def parsed_sync_trigger_allowed_origins(self) -> frozenset[str]:
        """Return normalized allowed Origin values for state-changing sync requests."""
        return frozenset(
            item.strip().rstrip("/").lower()
            for item in self.sync_trigger_allowed_origins.split(",")
            if item.strip()
        )

    def parsed_sync_trigger_allowed_hosts(self) -> frozenset[str]:
        """Return normalized allowed Host values for state-changing sync requests."""
        return frozenset(
            item.strip().lower()
            for item in self.sync_trigger_allowed_hosts.split(",")
            if item.strip()
        )

    def resolve_principal(self, *, authorization_header: str | None) -> PrincipalContext:
        """Resolve a trusted PrincipalContext from server config and Authorization header."""
        if self.auth_mode == "oidc_session":
            raise AnalyticalAuthenticationError(
                "OIDC browser session is required; static Bearer tokens are disabled "
                "in oidc_session mode."
            )
        if self.auth_mode == "local_dev":
            if self.app_env == "production":
                raise AnalyticalAuthorizationError(
                    "Unauthenticated local_dev mode is disabled in production."
                )
            return PrincipalContext.default_local_dev(
                can_trigger_sync=self.allow_local_dev_sync_trigger,
            )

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

        allowed_sources = frozenset(matched.allowed_source_codes)
        allowed_gsc = frozenset(matched.allowed_gsc_properties)
        allowed_ga4 = frozenset(matched.allowed_ga4_properties)
        allowed_ads = frozenset(matched.allowed_ads_accounts)
        fp = compute_auth_context_fingerprint(
            role=matched.role,
            allow_all_scopes=matched.allow_all_scopes,
            allowed_source_codes=allowed_sources,
            allowed_gsc_properties=allowed_gsc,
            allowed_ga4_properties=allowed_ga4,
            allowed_ads_accounts=allowed_ads,
            can_trigger_sync=matched.can_trigger_sync,
        )
        return PrincipalContext(
            principal_id=matched.principal_id,
            role=matched.role,
            allowed_source_codes=allowed_sources,
            allowed_gsc_properties=allowed_gsc,
            allowed_ga4_properties=allowed_ga4,
            allowed_ads_accounts=allowed_ads,
            allow_all_scopes=matched.allow_all_scopes,
            read_only=matched.read_only,
            can_trigger_sync=matched.can_trigger_sync,
            auth_mode="bearer_token",
            auth_context_fingerprint=fp,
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
                can_trigger_sync=False,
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
            can_trigger_sync=False,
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
