from collections.abc import AsyncIterator
from typing import Annotated, cast

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from product_intelligence.application.ads_queries import AdsQueryService
from product_intelligence.application.ai_analyst_service import AiAnalystService
from product_intelligence.application.ai_evidence_normalizer import AiEvidenceNormalizer
from product_intelligence.application.ai_tool_registry import AiToolRegistry
from product_intelligence.application.analytics_queries import AnalyticsQueryService
from product_intelligence.application.auth_service import AuthService
from product_intelligence.application.gsc_queries import GscQueryService
from product_intelligence.application.health_service import HealthService
from product_intelligence.application.intelligence_coordinator import (
    UnifiedIntelligenceCoordinator,
)
from product_intelligence.application.intelligence_service import UnifiedIntelligenceService
from product_intelligence.application.product_queries import ProductQueryService
from product_intelligence.application.reconciliation_service import ObservabilityQueryService
from product_intelligence.application.stewardship_service import StewardshipQueryService
from product_intelligence.application.sync_operations import SyncOperationsService
from product_intelligence.domain.ads import AdsQueryRepository
from product_intelligence.domain.ai_analyst import (
    AiAnalystLimits,
    AiRemoteExecutionPolicy,
    LlmClient,
    LlmUnavailableError,
)
from product_intelligence.domain.analytics import AnalyticsQueryRepository
from product_intelligence.domain.auth import (
    AnalyticalAuthorizationError,
    AuthSessionRepository,
    OidcProviderClient,
    PrincipalContext,
)
from product_intelligence.domain.gsc import GscQueryRepository
from product_intelligence.domain.health import DatabaseProbe
from product_intelligence.domain.intelligence import IntelligenceQueryRepository
from product_intelligence.domain.products import ProductQueryRepository
from product_intelligence.domain.reconciliation import ObservabilityQueryRepository
from product_intelligence.domain.stewardship import StewardshipQueryRepository
from product_intelligence.domain.sync import SyncStateRepository
from product_intelligence.infrastructure.auth import AuthlibOidcProviderClient
from product_intelligence.infrastructure.config import Settings, get_settings
from product_intelligence.infrastructure.db.ads_repository import SqlAlchemyAdsQueryRepository
from product_intelligence.infrastructure.db.analytics_repository import (
    SqlAlchemyAnalyticsQueryRepository,
)
from product_intelligence.infrastructure.db.auth_repository import SqlAlchemyAuthSessionRepository
from product_intelligence.infrastructure.db.gsc_repository import SqlAlchemyGscQueryRepository
from product_intelligence.infrastructure.db.health_probe import SqlAlchemyDatabaseProbe
from product_intelligence.infrastructure.db.intelligence import (
    SqlAlchemyAdsIntelligenceReader,
    SqlAlchemyAnalyticalReadScope,
    SqlAlchemyCatalogIntelligenceReader,
    SqlAlchemyGa4IntelligenceReader,
    SqlAlchemyGscIntelligenceReader,
)
from product_intelligence.infrastructure.db.product_repository import (
    SqlAlchemyProductQueryRepository,
)
from product_intelligence.infrastructure.db.reconciliation_repository import (
    SqlAlchemyObservabilityQueryRepository,
)
from product_intelligence.infrastructure.db.session import DatabaseManager
from product_intelligence.infrastructure.db.stewardship_repository import (
    SqlAlchemyStewardshipQueryRepository,
)
from product_intelligence.infrastructure.db.sync_repository import (
    SqlAlchemyReadOnlySyncMetadataLookup,
    SqlAlchemySyncStateRepository,
)
from product_intelligence.infrastructure.llm import (
    LlamaCppClientConfig,
    LlamaCppHttpClient,
    OpenAiResponsesClientConfig,
    OpenAiResponsesHttpClient,
)


def get_db_manager(request: Request) -> DatabaseManager:
    """Retrieve the application-scoped DatabaseManager from FastAPI state."""
    return cast(DatabaseManager, request.app.state.db_manager)


async def get_db_session(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> AsyncIterator[AsyncSession]:
    """Provide a request-scoped AsyncSession with automatic cleanup."""
    async with db_manager.session_factory() as session:
        yield session


def get_database_probe(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> DatabaseProbe:
    """Provide the concrete DatabaseProbe implementation."""
    return SqlAlchemyDatabaseProbe(db_manager.session_factory)


def get_health_service(
    db_probe: Annotated[DatabaseProbe, Depends(get_database_probe)],
) -> HealthService:
    """Provide the HealthService application service."""
    return HealthService(db_probe=db_probe)


def get_product_query_repository(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ProductQueryRepository:
    """Provide the concrete ProductQueryRepository implementation."""
    return SqlAlchemyProductQueryRepository(
        db_manager.session_factory,
        statement_timeout_ms=settings.analytical_statement_timeout_ms,
    )


_NON_IDLE_EXTENDING_PATHS: frozenset[str] = frozenset(
    {
        "/api/v1/sync/status",
        "/api/v1/sync/jobs",
        "/api/v1/auth/me",
    }
)


def get_auth_session_repository(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> AuthSessionRepository:
    """Provide the narrow PostgreSQL repository for OIDC flows and browser sessions."""
    return SqlAlchemyAuthSessionRepository(db_manager.session_factory)


def get_oidc_provider_client(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> OidcProviderClient | None:
    """Provide the shared per-worker AuthlibOidcProviderClient (or test override)."""
    if settings.auth_mode != "oidc_session":
        return None
    override = getattr(request.app.state, "oidc_provider_client", None)
    if override is not None:
        return cast(OidcProviderClient, override)
    cached = getattr(request.app.state, "_default_oidc_provider_client", None)
    if cached is not None:
        return cast(OidcProviderClient, cached)
    client = AuthlibOidcProviderClient(
        provider_kind=settings.oidc_provider_kind,
        issuer_url=settings.oidc_issuer_url or "",
        client_id=settings.oidc_client_id or "",
        client_secret=settings.oidc_client_secret or "",
        redirect_uri=settings.oidc_redirect_uri or "",
        tenant_id=settings.oidc_tenant_id,
        discovery_url=settings.oidc_discovery_url,
        jwks_cache_ttl_seconds=settings.oidc_jwks_cache_ttl_seconds,
        timeout_seconds=settings.oidc_timeout_seconds,
        allow_insecure_http=(
            settings.oidc_allow_insecure_http_for_tests and settings.app_env != "production"
        ),
    )
    request.app.state._default_oidc_provider_client = client
    return client


def get_auth_service(
    settings: Annotated[Settings, Depends(get_settings)],
    session_repo: Annotated[AuthSessionRepository, Depends(get_auth_session_repository)],
    oidc_client: Annotated[OidcProviderClient | None, Depends(get_oidc_provider_client)],
) -> AuthService | None:
    """Provide AuthService when AUTH_MODE=oidc_session."""
    if settings.auth_mode != "oidc_session" or oidc_client is None:
        return None
    return AuthService(
        session_repository=session_repo,
        oidc_client=oidc_client,
        access_assignments=settings.parse_oidc_access_assignments(),
        idle_timeout_minutes=settings.oidc_session_idle_minutes,
        max_session_hours=settings.oidc_session_max_hours,
        activity_touch_interval_seconds=settings.oidc_activity_touch_interval_seconds,
        flow_ttl_seconds=settings.oidc_flow_ttl_seconds,
    )


async def get_principal_context(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    auth_service: Annotated[AuthService | None, Depends(get_auth_service)],
) -> PrincipalContext:
    """Resolve PrincipalContext strictly from verified credentials/session and server config."""
    if settings.auth_mode == "oidc_session":
        assert auth_service is not None
        raw_cookie = request.cookies.get(settings.oidc_session_cookie_name())
        extend_idle = request.url.path not in _NON_IDLE_EXTENDING_PATHS
        return await auth_service.resolve_session_principal(
            raw_cookie,
            extend_idle_activity=extend_idle,
        )
    return settings.resolve_principal(
        authorization_header=request.headers.get("authorization"),
    )


def get_product_query_service(
    repository: Annotated[ProductQueryRepository, Depends(get_product_query_repository)],
    principal: Annotated[PrincipalContext, Depends(get_principal_context)],
) -> ProductQueryService:
    """Provide the ProductQueryService application service."""
    return ProductQueryService(repository=repository, default_principal=principal)


def get_observability_repository(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ObservabilityQueryRepository:
    """Provide the concrete ObservabilityQueryRepository implementation."""
    return SqlAlchemyObservabilityQueryRepository(
        db_manager.session_factory,
        statement_timeout_ms=settings.analytical_statement_timeout_ms,
    )


def get_observability_query_service(
    repository: Annotated[ObservabilityQueryRepository, Depends(get_observability_repository)],
    principal: Annotated[PrincipalContext, Depends(get_principal_context)],
) -> ObservabilityQueryService:
    """Provide the ObservabilityQueryService application service."""
    return ObservabilityQueryService(repository=repository, default_principal=principal)


def get_analytics_query_repository(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AnalyticsQueryRepository:
    """Provide the concrete AnalyticsQueryRepository implementation."""
    return SqlAlchemyAnalyticsQueryRepository(
        db_manager.session_factory,
        statement_timeout_ms=settings.analytical_statement_timeout_ms,
    )


def get_analytics_query_service(
    repository: Annotated[AnalyticsQueryRepository, Depends(get_analytics_query_repository)],
    settings: Annotated[Settings, Depends(get_settings)],
    principal: Annotated[PrincipalContext, Depends(get_principal_context)],
) -> AnalyticsQueryService:
    """Provide the AnalyticsQueryService application service."""
    return AnalyticsQueryService(
        repository=repository,
        window_policy=settings.analytical_window_policy(),
        default_principal=principal,
        classification_config=settings.parse_ga4_item_classification_config(),
    )


def get_gsc_query_repository(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> GscQueryRepository:
    """Provide the concrete GscQueryRepository implementation."""
    return SqlAlchemyGscQueryRepository(
        db_manager.session_factory,
        statement_timeout_ms=settings.analytical_statement_timeout_ms,
    )


def get_gsc_query_service(
    repository: Annotated[GscQueryRepository, Depends(get_gsc_query_repository)],
    settings: Annotated[Settings, Depends(get_settings)],
    principal: Annotated[PrincipalContext, Depends(get_principal_context)],
) -> GscQueryService:
    """Provide the GscQueryService application service."""
    return GscQueryService(
        repository=repository,
        window_policy=settings.analytical_window_policy(),
        default_principal=principal,
    )


def get_ads_query_repository(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AdsQueryRepository:
    """Provide the concrete AdsQueryRepository implementation."""
    return SqlAlchemyAdsQueryRepository(
        db_manager.session_factory,
        statement_timeout_ms=settings.analytical_statement_timeout_ms,
    )


def get_ads_query_service(
    repository: Annotated[AdsQueryRepository, Depends(get_ads_query_repository)],
    settings: Annotated[Settings, Depends(get_settings)],
    principal: Annotated[PrincipalContext, Depends(get_principal_context)],
) -> AdsQueryService:
    """Provide the AdsQueryService application service."""
    return AdsQueryService(
        repository=repository,
        window_policy=settings.analytical_window_policy(),
        default_principal=principal,
    )


def get_intelligence_query_repository(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> IntelligenceQueryRepository:
    """Provide the application intelligence coordinator backed by source read adapters."""
    return UnifiedIntelligenceCoordinator(
        read_scope=SqlAlchemyAnalyticalReadScope(
            db_manager.session_factory,
            statement_timeout_ms=settings.analytical_statement_timeout_ms,
        ),
        catalog_reader=SqlAlchemyCatalogIntelligenceReader(),
        gsc_reader=SqlAlchemyGscIntelligenceReader(),
        ga4_reader=SqlAlchemyGa4IntelligenceReader(),
        ads_reader=SqlAlchemyAdsIntelligenceReader(),
    )


def get_unified_intelligence_service(
    repository: Annotated[IntelligenceQueryRepository, Depends(get_intelligence_query_repository)],
    settings: Annotated[Settings, Depends(get_settings)],
    principal: Annotated[PrincipalContext, Depends(get_principal_context)],
) -> UnifiedIntelligenceService:
    """Provide the UnifiedIntelligenceService application service."""
    return UnifiedIntelligenceService(
        repository=repository,
        window_policy=settings.analytical_window_policy(),
        default_principal=principal,
    )


def get_llm_client(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> LlmClient:
    """Provide the explicitly configured LlmClient (or app-state test override)."""
    override = getattr(request.app.state, "ai_llm_client", None)
    if override is not None:
        return cast(LlmClient, override)
    if settings.ai_analyst_provider == "remote_api":
        if not settings.ai_analyst_allow_remote:
            raise LlmUnavailableError(
                "Remote AI inference is disabled (AI_ANALYST_ALLOW_REMOTE=false)."
            )
        if not settings.ai_analyst_allow_real_data_remote:
            raise AnalyticalAuthorizationError(
                "Remote AI inference over live or commercial database observations is forbidden "
                "(AI_ANALYST_ALLOW_REAL_DATA_REMOTE=false)."
            )
        if (
            not settings.ai_analyst_remote_api_key
            or not settings.ai_analyst_remote_model_id
            or settings.ai_analyst_remote_max_context_tokens is None
        ):
            raise LlmUnavailableError("Remote AI inference provider is missing configuration.")
        return OpenAiResponsesHttpClient(
            OpenAiResponsesClientConfig(
                api_key=settings.ai_analyst_remote_api_key,
                model_id=settings.ai_analyst_remote_model_id,
                base_url=settings.ai_analyst_remote_api_base_url,
                max_context_tokens=settings.ai_analyst_remote_max_context_tokens,
                timeout_seconds=settings.ai_analyst_timeout_seconds,
                max_retries=settings.ai_analyst_remote_max_retries,
                store_responses=settings.ai_analyst_remote_store_responses,
            )
        )
    if settings.ai_analyst_provider != "local_llama_cpp":
        raise LlmUnavailableError(
            f"AI analyst provider '{settings.ai_analyst_provider}' is disabled or not "
            "configured in this deployment."
        )
    return LlamaCppHttpClient(
        LlamaCppClientConfig(
            base_url=settings.ai_analyst_llm_base_url,
            model_id=settings.ai_analyst_model_id,
            seed=settings.ai_analyst_seed,
            timeout_seconds=settings.ai_analyst_timeout_seconds,
        )
    )


get_local_llm_client = get_llm_client


def get_ai_tool_registry(
    intelligence_service: Annotated[
        UnifiedIntelligenceService, Depends(get_unified_intelligence_service)
    ],
    gsc_service: Annotated[GscQueryService, Depends(get_gsc_query_service)],
    analytics_service: Annotated[AnalyticsQueryService, Depends(get_analytics_query_service)],
    ads_service: Annotated[AdsQueryService, Depends(get_ads_query_service)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AiToolRegistry:
    """Provide the 7-tool deterministic AI analyst registry."""
    return AiToolRegistry(
        intelligence_service=intelligence_service,
        gsc_service=gsc_service,
        analytics_service=analytics_service,
        ads_service=ads_service,
        normalizer=AiEvidenceNormalizer(
            max_payload_bytes=settings.ai_analyst_max_evidence_payload_bytes
        ),
        window_policy=settings.analytical_window_policy(),
    )


def get_ai_analyst_service(
    tool_registry: Annotated[AiToolRegistry, Depends(get_ai_tool_registry)],
    llm_client: Annotated[LlmClient, Depends(get_llm_client)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AiAnalystService:
    """Provide the bounded AiAnalystService application orchestrator."""
    return AiAnalystService(
        tool_registry=tool_registry,
        llm_client=llm_client,
        limits=AiAnalystLimits(
            max_question_chars=settings.ai_analyst_max_question_chars,
            max_tool_calls=settings.ai_analyst_max_tool_calls,
            max_execution_seconds=settings.ai_analyst_timeout_seconds,
            max_evidence_payload_bytes=settings.ai_analyst_max_evidence_payload_bytes,
            max_cumulative_evidence_tokens=settings.ai_analyst_max_cumulative_evidence_tokens,
            max_prompt_tokens=settings.ai_analyst_max_prompt_tokens,
            max_completion_tokens=settings.ai_analyst_max_completion_tokens,
        ),
        remote_policy=AiRemoteExecutionPolicy(
            data_origin="live_or_commercial_db",
            allow_remote=settings.ai_analyst_allow_remote,
            allow_real_data_remote=settings.ai_analyst_allow_real_data_remote,
        ),
    )


def get_stewardship_query_repository(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> StewardshipQueryRepository:
    """Provide the concrete StewardshipQueryRepository implementation."""
    return SqlAlchemyStewardshipQueryRepository(
        db_manager.session_factory,
        statement_timeout_ms=settings.analytical_statement_timeout_ms,
    )


def get_stewardship_query_service(
    stewardship_repo: Annotated[
        StewardshipQueryRepository, Depends(get_stewardship_query_repository)
    ],
    analytics_repo: Annotated[AnalyticsQueryRepository, Depends(get_analytics_query_repository)],
    ads_repo: Annotated[AdsQueryRepository, Depends(get_ads_query_repository)],
    gsc_repo: Annotated[GscQueryRepository, Depends(get_gsc_query_repository)],
    settings: Annotated[Settings, Depends(get_settings)],
    principal: Annotated[PrincipalContext, Depends(get_principal_context)],
) -> StewardshipQueryService:
    """Provide the StewardshipQueryService application service."""
    return StewardshipQueryService(
        stewardship_repo=stewardship_repo,
        analytics_repo=analytics_repo,
        ads_repo=ads_repo,
        gsc_repo=gsc_repo,
        window_policy=settings.analytical_window_policy(),
        classification_config=settings.parse_ga4_item_classification_config(),
        default_principal=principal,
    )


def get_sync_state_repository(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SyncStateRepository:
    """Provide the durable PostgreSQL SyncStateRepository for operational sync API routes."""
    return SqlAlchemySyncStateRepository(
        db_manager.session_factory,
        statement_timeout_ms=settings.analytical_statement_timeout_ms,
    )


def get_sync_operations_service(
    sync_repo: Annotated[SyncStateRepository, Depends(get_sync_state_repository)],
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_settings)],
    principal: Annotated[PrincipalContext, Depends(get_principal_context)],
) -> SyncOperationsService:
    """Provide the SyncOperationsService application service (zero connector imports)."""
    return SyncOperationsService(
        sync_repository=sync_repo,
        metadata_lookup=SqlAlchemyReadOnlySyncMetadataLookup(
            db_manager.session_factory,
            statement_timeout_ms=settings.analytical_statement_timeout_ms,
        ),
        default_principal=principal,
        worker_stale_seconds=settings.sync_worker_stale_seconds,
    )


AppSettings = Annotated[Settings, Depends(get_settings)]
PrincipalContextDep = Annotated[PrincipalContext, Depends(get_principal_context)]
HealthServiceDep = Annotated[HealthService, Depends(get_health_service)]
ProductQueryServiceDep = Annotated[ProductQueryService, Depends(get_product_query_service)]
ObservabilityQueryServiceDep = Annotated[
    ObservabilityQueryService, Depends(get_observability_query_service)
]
StewardshipQueryServiceDep = Annotated[
    StewardshipQueryService, Depends(get_stewardship_query_service)
]
AnalyticsQueryServiceDep = Annotated[AnalyticsQueryService, Depends(get_analytics_query_service)]
GscQueryServiceDep = Annotated[GscQueryService, Depends(get_gsc_query_service)]
AdsQueryServiceDep = Annotated[AdsQueryService, Depends(get_ads_query_service)]
UnifiedIntelligenceServiceDep = Annotated[
    UnifiedIntelligenceService, Depends(get_unified_intelligence_service)
]
AiAnalystServiceDep = Annotated[AiAnalystService, Depends(get_ai_analyst_service)]
