"""Read-only Google Ads API v26 connector package."""

from product_intelligence.infrastructure.ads.client import (
    HttpxGoogleAdsClient,
    ServiceAccountAdsTokenProvider,
)

__all__ = ["HttpxGoogleAdsClient", "ServiceAccountAdsTokenProvider"]
