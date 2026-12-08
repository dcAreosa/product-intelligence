import logging
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from product_intelligence.api.errors import (
    REQUEST_ID_HEADER,
    ApiErrorCode,
    ApiErrorResponse,
    code_for_status,
    format_validation_errors,
    sanitize_request_id,
)
from product_intelligence.api.v1.router import api_v1_router
from product_intelligence.domain.ai_analyst import (
    LlmCancelledError,
    LlmCapabilityError,
    LlmMalformedResponseError,
    LlmTimeoutError,
    LlmUnavailableError,
)
from product_intelligence.domain.auth import (
    AnalyticalAuthenticationError,
    AnalyticalAuthorizationError,
    OidcFlowError,
)
from product_intelligence.domain.policies import AnalyticalTimeoutError
from product_intelligence.infrastructure.config import Settings, get_settings
from product_intelligence.infrastructure.db.session import DatabaseManager
from product_intelligence.infrastructure.logging import configure_logging, request_id_var

logger = logging.getLogger("product_intelligence.api")


def _request_id_for(request: Request) -> str:
    existing = getattr(request.state, "request_id", None)
    if isinstance(existing, str) and existing:
        return existing
    generated = sanitize_request_id(request.headers.get(REQUEST_ID_HEADER)) or uuid.uuid4().hex[:16]
    request.state.request_id = generated
    return generated


def _error_response(
    *,
    request: Request,
    status_code: int,
    detail: str,
    code: ApiErrorCode,
    headers: dict[str, str] | None = None,
    errors: list[dict[str, object]] | None = None,
) -> JSONResponse:
    req_id = _request_id_for(request)
    payload = ApiErrorResponse(
        detail=detail,
        code=code,
        request_id=req_id,
        errors=None,
    ).model_dump(exclude_none=True)
    if errors is not None:
        payload["errors"] = errors
    response_headers = dict(headers) if headers else {}
    response_headers[REQUEST_ID_HEADER] = req_id
    return JSONResponse(status_code=status_code, content=payload, headers=response_headers)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    """Initialize and clean up application-scoped resources."""
    settings: Settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    app.state.db_manager = db_manager
    try:
        yield
    finally:
        await db_manager.dispose()


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application."""
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.2.0",
        docs_url="/api/docs" if settings.app_env != "production" else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.app_env != "production" else None,
        lifespan=lifespan,
    )
    app.include_router(api_v1_router)

    @app.middleware("http")
    async def attach_request_correlation(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        req_id = (
            sanitize_request_id(request.headers.get(REQUEST_ID_HEADER)) or uuid.uuid4().hex[:16]
        )
        request.state.request_id = req_id
        token = request_id_var.set(req_id)
        try:
            response = await call_next(request)
        finally:
            request_id_var.reset(token)
        response.headers[REQUEST_ID_HEADER] = req_id
        path = request.url.path
        if path.startswith("/api/v1/") and not path.startswith("/api/v1/health/"):
            response.headers.setdefault("Cache-Control", "no-store")
        if path.startswith("/api/v1/auth/"):
            response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        summary, items = format_validation_errors(exc)
        return _error_response(
            request=request,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=summary,
            code="validation_error",
            errors=[item.model_dump() for item in items],
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(
        request: Request,
        exc: HTTPException,
    ) -> JSONResponse:
        detail = exc.detail or "Request rejected."
        code = code_for_status(exc.status_code)
        if exc.status_code >= 500:
            logger.error(
                "HTTP %s (%s) on %s %s",
                exc.status_code,
                code,
                request.method,
                request.url.path,
            )
        return _error_response(
            request=request,
            status_code=exc.status_code,
            detail=detail,
            code=code,
            headers=dict(exc.headers) if exc.headers else None,
        )

    @app.exception_handler(OidcFlowError)
    async def handle_oidc_flow_error(
        request: Request,
        exc: OidcFlowError,
    ) -> JSONResponse:
        logger.warning(
            "OIDC authentication flow rejected on %s %s: %s",
            request.method,
            request.url.path,
            exc,
        )
        return _error_response(
            request=request,
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Authentication flow validation failed. Please sign in again.",
            code="bad_request",
        )

    @app.exception_handler(AnalyticalTimeoutError)
    async def handle_analytical_timeout(
        request: Request,
        exc: AnalyticalTimeoutError,
    ) -> JSONResponse:
        logger.warning(
            "Analytical query timed out on %s %s",
            request.method,
            request.url.path,
        )
        return _error_response(
            request=request,
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=str(exc),
            code="query_timeout",
        )

    @app.exception_handler(LlmTimeoutError)
    async def handle_llm_timeout(
        request: Request,
        exc: LlmTimeoutError,
    ) -> JSONResponse:
        logger.warning(
            "AI analyst timed out on %s %s",
            request.method,
            request.url.path,
        )
        return _error_response(
            request=request,
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=str(exc),
            code="query_timeout",
        )

    @app.exception_handler(LlmUnavailableError)
    async def handle_llm_unavailable(
        request: Request,
        exc: LlmUnavailableError,
    ) -> JSONResponse:
        return _error_response(
            request=request,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
            code="service_unavailable",
        )

    @app.exception_handler(LlmCapabilityError)
    async def handle_llm_capability(
        request: Request,
        exc: LlmCapabilityError,
    ) -> JSONResponse:
        return _error_response(
            request=request,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
            code="service_unavailable",
        )

    @app.exception_handler(LlmMalformedResponseError)
    async def handle_llm_malformed(
        request: Request,
        exc: LlmMalformedResponseError,
    ) -> JSONResponse:
        return _error_response(
            request=request,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
            code="service_unavailable",
        )

    @app.exception_handler(LlmCancelledError)
    async def handle_llm_cancelled(
        request: Request,
        exc: LlmCancelledError,
    ) -> JSONResponse:
        return _error_response(
            request=request,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
            code="service_unavailable",
        )

    @app.exception_handler(AnalyticalAuthenticationError)
    async def handle_analytical_authentication(
        request: Request,
        exc: AnalyticalAuthenticationError,
    ) -> JSONResponse:
        return _error_response(
            request=request,
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            code="authentication_required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    @app.exception_handler(AnalyticalAuthorizationError)
    async def handle_analytical_authorization(
        request: Request,
        exc: AnalyticalAuthorizationError,
    ) -> JSONResponse:
        return _error_response(
            request=request,
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
            code="authorization_forbidden",
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(
        request: Request,
        exc: Exception,
    ) -> JSONResponse:
        logger.exception(
            "Unhandled error (%s) on %s %s",
            type(exc).__name__,
            request.method,
            request.url.path,
        )
        return _error_response(
            request=request,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An unexpected internal server error occurred.",
            code="internal_error",
        )

    return app


app = create_app()
