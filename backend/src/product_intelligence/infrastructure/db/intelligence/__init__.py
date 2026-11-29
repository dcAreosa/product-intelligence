"""Cohesive SQLAlchemy read adapters for Unified Product Intelligence."""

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
    SliceLookupCache,
    SqlAlchemyAnalyticalReadContext,
    SqlAlchemyAnalyticalReadScope,
)

__all__ = [
    "SliceLookupCache",
    "SqlAlchemyAdsIntelligenceReader",
    "SqlAlchemyAnalyticalReadContext",
    "SqlAlchemyAnalyticalReadScope",
    "SqlAlchemyCatalogIntelligenceReader",
    "SqlAlchemyGa4IntelligenceReader",
    "SqlAlchemyGscIntelligenceReader",
]
