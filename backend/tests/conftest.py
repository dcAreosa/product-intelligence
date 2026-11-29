from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from product_intelligence.main import create_app


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """Provide an AsyncClient bound to a fresh FastAPI app instance."""
    app = create_app()
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            yield async_client
