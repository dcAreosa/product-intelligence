import os
import socket

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from product_intelligence.api.dependencies import get_database_probe
from product_intelligence.domain.health import DatabaseProbe
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.main import create_app


class _HealthyProbe(DatabaseProbe):
    async def check(self) -> bool:
        return True


class _UnhealthyProbe(DatabaseProbe):
    async def check(self) -> bool:
        return False


async def test_liveness_endpoint_returns_200(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health/live")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert "service" in payload
    assert "environment" in payload


async def test_readiness_endpoint_returns_200_when_db_ok() -> None:
    app: FastAPI = create_app()
    app.dependency_overrides[get_database_probe] = lambda: _HealthyProbe()
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/api/v1/health/ready")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["database"] == "ok"


async def test_readiness_endpoint_returns_503_when_db_unavailable() -> None:
    app: FastAPI = create_app()
    app.dependency_overrides[get_database_probe] = lambda: _UnhealthyProbe()
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json()["status"] == "degraded"
    assert response.json()["database"] == "unavailable"


async def test_readiness_endpoint_against_real_postgres(client: AsyncClient) -> None:
    settings = get_settings()
    try:
        with socket.create_connection(
            (settings.postgres_host, settings.postgres_port),
            timeout=1.0,
        ):
            pass
    except OSError:
        if os.getenv("CI"):
            raise
        pytest.skip("PostgreSQL is not reachable locally; start with 'make up'")

    response = await client.get("/api/v1/health/ready")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["database"] == "ok"
