from dataclasses import replace

from product_intelligence.domain.auth import AnalyticalAuthorizationError, PrincipalContext
from product_intelligence.domain.products import (
    ProductListPage,
    ProductListQuery,
    ProductQueryRepository,
)


class ProductQueryService:
    """Application service for browsing and filtering persisted products."""

    def __init__(
        self,
        repository: ProductQueryRepository,
        default_principal: PrincipalContext | None = None,
    ) -> None:
        self._repository = repository
        self._default_principal = default_principal

    def _require_principal(self, principal: PrincipalContext | None) -> PrincipalContext:
        caller = principal if principal is not None else self._default_principal
        if caller is None:
            raise AnalyticalAuthorizationError("Caller PrincipalContext is required.")
        return caller

    async def list_products(
        self,
        query: ProductListQuery,
        *,
        principal: PrincipalContext | None = None,
    ) -> ProductListPage:
        """Return a paginated, deterministically ordered product list within caller scope."""
        caller = self._require_principal(principal)
        if query.source_code is not None:
            caller.require_source(query.source_code)
        effective_query = query
        if not caller.allow_all_scopes:
            allowed = tuple(sorted(caller.allowed_source_codes))
            if query.allowed_source_codes is not None:
                allowed = tuple(c for c in query.allowed_source_codes if c in allowed)
            effective_query = replace(query, allowed_source_codes=allowed)
        return await self._repository.list_products(effective_query)
