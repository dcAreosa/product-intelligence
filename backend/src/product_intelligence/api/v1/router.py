from fastapi import APIRouter

from product_intelligence.api.errors import ApiErrorResponse
from product_intelligence.api.v1.ads import router as ads_router
from product_intelligence.api.v1.ai_analyst import router as ai_analyst_router
from product_intelligence.api.v1.analytics import router as analytics_router
from product_intelligence.api.v1.auth import router as auth_router
from product_intelligence.api.v1.gsc import router as gsc_router
from product_intelligence.api.v1.health import router as health_router
from product_intelligence.api.v1.ingestion import router as ingestion_router
from product_intelligence.api.v1.intelligence import router as intelligence_router
from product_intelligence.api.v1.products import router as products_router
from product_intelligence.api.v1.reconciliation import router as reconciliation_router
from product_intelligence.api.v1.stewardship import router as stewardship_router
from product_intelligence.api.v1.sync import router as sync_router

api_v1_router = APIRouter(
    prefix="/api/v1",
    responses={
        401: {"model": ApiErrorResponse, "description": "Authentication required or invalid."},
        403: {"model": ApiErrorResponse, "description": "Caller lacks scope for requested data."},
        422: {"model": ApiErrorResponse, "description": "Validation or analytical rule error."},
        504: {"model": ApiErrorResponse, "description": "Read-only analytical query timed out."},
    },
)
api_v1_router.include_router(health_router)
api_v1_router.include_router(auth_router)
api_v1_router.include_router(products_router)
api_v1_router.include_router(ingestion_router)
api_v1_router.include_router(reconciliation_router)
api_v1_router.include_router(stewardship_router)
api_v1_router.include_router(sync_router)
api_v1_router.include_router(analytics_router)
api_v1_router.include_router(gsc_router)
api_v1_router.include_router(ads_router)
api_v1_router.include_router(intelligence_router)
api_v1_router.include_router(ai_analyst_router)
