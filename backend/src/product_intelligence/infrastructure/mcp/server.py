"""Read-only stdio MCP server exposing PIP's 7 audited analytical tools."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from typing import Any, Literal, cast

from mcp import types
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from product_intelligence.application.ads_queries import AdsQueryService
from product_intelligence.application.ai_evidence_normalizer import AiEvidenceNormalizer
from product_intelligence.application.ai_tool_registry import (
    AiToolRegistry,
    ToolExecutionFailure,
    ToolExecutionSuccess,
)
from product_intelligence.application.analytics_queries import AnalyticsQueryService
from product_intelligence.application.gsc_queries import GscQueryService
from product_intelligence.application.intelligence_service import UnifiedIntelligenceService
from product_intelligence.domain.ai_analyst import (
    ALLOWED_AI_TOOLS,
    AiMcpDataExposurePolicy,
    AiToolDefinition,
    AiToolErrorCode,
    AiToolName,
    redact_sensitive_text,
)
from product_intelligence.domain.auth import PrincipalContext
from product_intelligence.infrastructure.config import Settings
from product_intelligence.infrastructure.db.ads_repository import SqlAlchemyAdsQueryRepository
from product_intelligence.infrastructure.db.analytics_repository import (
    SqlAlchemyAnalyticsQueryRepository,
)
from product_intelligence.infrastructure.db.gsc_repository import SqlAlchemyGscQueryRepository
from product_intelligence.infrastructure.db.intelligence.ads_reader import (
    SqlAlchemyAdsIntelligenceReader,
)
from product_intelligence.infrastructure.db.intelligence.catalog_reader import (
    SqlAlchemyCatalogIntelligenceReader,
)
from product_intelligence.infrastructure.db.intelligence.ga4_reader import (
    SqlAlchemyGa4IntelligenceReader,
)
from product_intelligence.infrastructure.db.intelligence.gsc_reader import (
    SqlAlchemyGscIntelligenceReader,
)
from product_intelligence.infrastructure.db.intelligence.read_session import (
    SqlAlchemyAnalyticalReadScope,
)
from product_intelligence.infrastructure.db.session import DatabaseManager

logger = logging.getLogger(__name__)

McpErrorCategory = Literal[
    "invalid_arguments",
    "unauthorized_or_incompatible_scope",
    "unavailable_observations",
    "database_timeout",
    "execution_error",
]

_TOOL_TITLES: dict[AiToolName, str] = {
    "get_intelligence_context": "Get Intelligence Context",
    "search_unified_products": "Search Unified Products",
    "get_product_performance": "Get Product Performance",
    "compare_products": "Compare Products",
    "compare_periods": "Compare Periods",
    "compare_cohort": "Compare Cohort",
    "get_channel_overview": "Get Channel Overview",
}

_ERROR_CATEGORY_BY_CODE: dict[AiToolErrorCode, McpErrorCategory] = {
    "validation_error": "invalid_arguments",
    "authorization_forbidden": "unauthorized_or_incompatible_scope",
    "incompatible_scope": "unauthorized_or_incompatible_scope",
    "not_found": "unavailable_observations",
    "execution_timeout": "database_timeout",
    "budget_exceeded": "execution_error",
    "execution_error": "execution_error",
}

_SERVER_INSTRUCTIONS = (
    "Read-only Product Intelligence Platform (PIP) analytical MCP server.\n"
    "Strict analytical rules:\n"
    "1. Call get_intelligence_context first when store, GSC property, GA4 property, "
    "or Google Ads account codes or valid date coverages are unknown.\n"
    "2. Never mix separate WooCommerce stores, currencies, GA4 properties, GSC properties, "
    "or Google Ads accounts.\n"
    "3. Respect channel grains: WooCommerce price is point-in-time snapshot state (never summed); "
    "GSC is page/day URL grain; GA4 is item/day grain; Google Ads splits Shopping SKU rows from "
    "unattributed campaign totals. Never divide GA4 purchases by GSC clicks.\n"
    "4. Preserve metric status distinctions: null / not_observed / withheld / ambiguous_identity "
    "are NOT zero; observed_zero is explicitly 0. Always report provenance, coverages, and "
    "limitations from tool outputs.\n"
    "5. Default MCP mode exposes synthetic demo data only unless real commercial data is "
    "explicitly authorized on the server."
)


@dataclass(frozen=True, slots=True)
class McpServerRuntime:
    """Server-owned analytical runtime shared across a single stdio MCP connection."""

    registry: AiToolRegistry
    principal: PrincipalContext
    exposure_policy: AiMcpDataExposurePolicy
    max_evidence_payload_bytes: int


def _resolve_server_version() -> str:
    for dist_name in ("product-intelligence-backend", "product-intelligence"):
        try:
            return package_version(dist_name)
        except PackageNotFoundError:
            continue
    return "0.2.0"


def _build_registry(settings: Settings, db_manager: DatabaseManager) -> AiToolRegistry:
    window_policy = settings.analytical_window_policy()
    timeout_ms = settings.analytical_statement_timeout_ms
    session_factory = db_manager.session_factory

    intelligence_service = UnifiedIntelligenceService.from_readers(
        read_scope=SqlAlchemyAnalyticalReadScope(
            session_factory,
            statement_timeout_ms=timeout_ms,
        ),
        catalog_reader=SqlAlchemyCatalogIntelligenceReader(),
        gsc_reader=SqlAlchemyGscIntelligenceReader(),
        ga4_reader=SqlAlchemyGa4IntelligenceReader(),
        ads_reader=SqlAlchemyAdsIntelligenceReader(),
        window_policy=window_policy,
    )
    gsc_service = GscQueryService(
        repository=SqlAlchemyGscQueryRepository(
            session_factory,
            statement_timeout_ms=timeout_ms,
        ),
        window_policy=window_policy,
    )
    analytics_service = AnalyticsQueryService(
        repository=SqlAlchemyAnalyticsQueryRepository(
            session_factory,
            statement_timeout_ms=timeout_ms,
        ),
        window_policy=window_policy,
    )
    ads_service = AdsQueryService(
        repository=SqlAlchemyAdsQueryRepository(
            session_factory,
            statement_timeout_ms=timeout_ms,
        ),
        window_policy=window_policy,
    )
    normalizer = AiEvidenceNormalizer(
        max_payload_bytes=settings.ai_analyst_max_evidence_payload_bytes,
    )
    return AiToolRegistry(
        intelligence_service=intelligence_service,
        gsc_service=gsc_service,
        analytics_service=analytics_service,
        ads_service=ads_service,
        normalizer=normalizer,
        window_policy=window_policy,
    )


def default_runtime_lifespan(
    settings: Settings,
) -> Callable[[Server[McpServerRuntime]], AbstractAsyncContextManager[McpServerRuntime]]:
    """Build an async lifespan factory creating scoped read-only services per connection."""
    resolved_principal = settings.resolve_mcp_principal()
    exposure_policy = settings.mcp_exposure_policy()
    clamped_principal = exposure_policy.clamp_principal(resolved_principal)

    @asynccontextmanager
    async def _lifespan(_server: Server[McpServerRuntime]) -> AsyncGenerator[McpServerRuntime]:
        db_manager = DatabaseManager(settings.database_url)
        try:
            registry = _build_registry(settings, db_manager)
            logger.info(
                "Started PIP read-only MCP runtime principal=%s allow_real_data=%s",
                clamped_principal.principal_id,
                exposure_policy.allow_real_data,
            )
            yield McpServerRuntime(
                registry=registry,
                principal=clamped_principal,
                exposure_policy=exposure_policy,
                max_evidence_payload_bytes=settings.ai_analyst_max_evidence_payload_bytes,
            )
        finally:
            await db_manager.dispose()
            logger.info("Disposed PIP MCP database manager.")

    return _lifespan


def _mcp_tool_from_definition(tool_def: AiToolDefinition) -> types.Tool:
    title = _TOOL_TITLES[tool_def.name]
    return types.Tool(
        name=tool_def.name,
        title=title,
        description=tool_def.description,
        input_schema=dict(tool_def.parameters_json_schema),
        annotations=types.ToolAnnotations(
            title=title,
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )


def _error_result(
    *,
    tool_name: str,
    call_id: str,
    category: McpErrorCategory,
    error_code: AiToolErrorCode,
    message: str,
) -> types.CallToolResult:
    payload: dict[str, Any] = {
        "status": "error",
        "error_category": category,
        "error_code": error_code,
        "tool_name": tool_name,
        "call_id": call_id,
        "message": redact_sensitive_text(message),
    }
    return types.CallToolResult(
        content=[
            types.TextContent(
                type="text",
                text=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            )
        ],
        structured_content=payload,
        is_error=True,
    )


def build_mcp_server(
    *,
    settings: Settings,
    lifespan_factory: (
        Callable[[Server[McpServerRuntime]], AbstractAsyncContextManager[McpServerRuntime]] | None
    ) = None,
) -> Server[McpServerRuntime]:
    """Construct the read-only MCP Server exposing only PIP's 7 analytical tools."""
    resolved_lifespan = lifespan_factory or default_runtime_lifespan(settings)

    async def handle_list_tools(
        ctx: ServerRequestContext[McpServerRuntime],
        _params: types.PaginatedRequestParams | None,
    ) -> types.ListToolsResult:
        runtime = ctx.lifespan_context
        tools = [
            _mcp_tool_from_definition(tool_def) for tool_def in runtime.registry.tool_definitions()
        ]
        return types.ListToolsResult(tools=tools)

    async def handle_call_tool(
        ctx: ServerRequestContext[McpServerRuntime],
        params: types.CallToolRequestParams,
    ) -> types.CallToolResult:
        runtime = ctx.lifespan_context
        tool_name = params.name
        call_id = f"mcp-{ctx.request_id}" if ctx.request_id is not None else "mcp-call"

        if tool_name not in ALLOWED_AI_TOOLS:
            return _error_result(
                tool_name=tool_name,
                call_id=call_id,
                category="invalid_arguments",
                error_code="validation_error",
                message=(
                    f"Unknown tool {tool_name!r}. Allowed read-only tools: "
                    f"{', '.join(ALLOWED_AI_TOOLS)}."
                ),
            )

        raw_arguments: dict[str, Any] = (
            dict(params.arguments) if params.arguments is not None else {}
        )
        arg_allowed, refusal_reason = runtime.exposure_policy.validate_tool_arguments(raw_arguments)
        if not arg_allowed:
            logger.warning(
                "MCP policy rejected tool=%s call_id=%s principal=%s",
                tool_name,
                call_id,
                runtime.principal.principal_id,
            )
            return _error_result(
                tool_name=tool_name,
                call_id=call_id,
                category="unauthorized_or_incompatible_scope",
                error_code="authorization_forbidden",
                message=refusal_reason or "Unauthorized MCP data scope.",
            )

        clamped_principal = runtime.exposure_policy.clamp_principal(runtime.principal)
        try:
            outcome = await runtime.registry.execute_tool(
                call_id=call_id,
                tool_name=tool_name,
                raw_arguments=raw_arguments,
                principal=clamped_principal,
            )
        except Exception as exc:
            sanitized = redact_sensitive_text(str(exc))
            logger.exception(
                "MCP tool execution failure tool=%s call_id=%s err=%s",
                tool_name,
                call_id,
                type(exc).__name__,
            )
            is_timeout = "timeout" in sanitized.lower() or "querycanceled" in sanitized.lower()
            return _error_result(
                tool_name=tool_name,
                call_id=call_id,
                category="database_timeout" if is_timeout else "execution_error",
                error_code="execution_timeout" if is_timeout else "execution_error",
                message=(
                    "Analytical query exceeded database timeout."
                    if is_timeout
                    else "Internal error executing analytical tool."
                ),
            )

        if isinstance(outcome, ToolExecutionFailure):
            category = _ERROR_CATEGORY_BY_CODE.get(outcome.error_code, "execution_error")
            logger.info(
                "MCP tool error tool=%s call_id=%s error_code=%s category=%s",
                tool_name,
                call_id,
                outcome.error_code,
                category,
            )
            return _error_result(
                tool_name=outcome.tool_name,
                call_id=outcome.call_id,
                category=category,
                error_code=outcome.error_code,
                message=outcome.error_message,
            )

        assert isinstance(outcome, ToolExecutionSuccess)
        payload = outcome.payload
        output_ok, output_reason = runtime.exposure_policy.verify_output_payload(payload)
        if not output_ok:
            logger.warning(
                "MCP output boundary withheld payload tool=%s call_id=%s principal=%s",
                tool_name,
                call_id,
                clamped_principal.principal_id,
            )
            return _error_result(
                tool_name=tool_name,
                call_id=call_id,
                category="unauthorized_or_incompatible_scope",
                error_code="authorization_forbidden",
                message=output_reason or "MCP output withheld by data exposure policy.",
            )

        serialized = payload.serialized_json
        if len(serialized.encode("utf-8")) > runtime.max_evidence_payload_bytes:
            return _error_result(
                tool_name=tool_name,
                call_id=call_id,
                category="execution_error",
                error_code="budget_exceeded",
                message=(
                    f"Tool output exceeded byte limit ({runtime.max_evidence_payload_bytes} bytes)."
                ),
            )

        parsed_obj: object = json.loads(serialized)
        structured_obj: dict[str, Any] | None = (
            cast(dict[str, Any], parsed_obj) if isinstance(parsed_obj, dict) else None
        )
        logger.info(
            "MCP tool ok tool=%s call_id=%s bytes=%d duration_ms=%.1f compacted=%s",
            tool_name,
            call_id,
            payload.payload_bytes,
            outcome.duration_ms,
            payload.compacted,
        )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=serialized)],
            structured_content=structured_obj,
            is_error=False,
        )

    return Server[McpServerRuntime](
        name="product-intelligence-analyst",
        version=_resolve_server_version(),
        title="Product Intelligence Platform (PIP) Read-Only Analyst",
        description=(
            "Read-only analytical MCP server for WooCommerce, WPML, Google Search Console, "
            "GA4 ecommerce items, and Google Ads Shopping performance."
        ),
        instructions=_SERVER_INSTRUCTIONS,
        lifespan=resolved_lifespan,
        on_list_tools=handle_list_tools,
        on_call_tool=handle_call_tool,
    )


async def run_mcp_stdio(settings: Settings) -> int:
    """Run the read-only PIP MCP server over standard input/output."""
    server = build_mcp_server(settings=settings)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )
    return 0
