"""Domain contracts for the replaceable read-only GA4 Data API v1beta connector."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol

from product_intelligence.domain.analytics import (
    Ga4ImportSummary,
    ItemIdStrategy,
    PropertyLifecycleStatus,
)

GA4_READONLY_SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
GA4_ITEM_REPORT_DIMENSIONS: tuple[str, ...] = ("date", "itemId", "itemVariant")
GA4_ITEM_REPORT_METRICS: tuple[str, ...] = (
    "itemsViewed",
    "itemsAddedToCart",
    "itemsPurchased",
    "itemRevenue",
)


class Ga4TransportError(RuntimeError):
    """Raised when the GA4 Data API v1beta transport fails or returns an error."""


class Ga4ConfigurationError(ValueError):
    """Raised when GA4 connector configuration or credentials are invalid or missing."""


@dataclass(frozen=True, slots=True)
class Ga4ConnectorConfig:
    """Validated GA4 connector configuration with redacted credential representation."""

    property_code: str
    ga4_property_id: str
    display_name: str
    time_zone: str
    currency_code: str
    eligible_source_codes: tuple[str, ...]
    item_id_strategy: ItemIdStrategy = "sku_then_external_id"
    lifecycle_status: PropertyLifecycleStatus = "active"
    is_preferred: bool = False
    credentials_path: str | None = None
    credentials_json: str | None = None
    timeout_seconds: float = 30.0
    page_limit: int = 10000
    max_retries: int = 3

    def __repr__(self) -> str:
        cred_path_repr = "'[REDACTED]'" if self.credentials_path else "None"
        cred_json_repr = "'[REDACTED]'" if self.credentials_json else "None"
        return (
            "Ga4ConnectorConfig("
            f"property_code={self.property_code!r}, "
            f"ga4_property_id={self.ga4_property_id!r}, "
            f"display_name={self.display_name!r}, "
            f"time_zone={self.time_zone!r}, "
            f"currency_code={self.currency_code!r}, "
            f"eligible_source_codes={self.eligible_source_codes!r}, "
            f"item_id_strategy={self.item_id_strategy!r}, "
            f"credentials_path={cred_path_repr}, "
            f"credentials_json={cred_json_repr}, "
            f"timeout_seconds={self.timeout_seconds!r}, "
            f"page_limit={self.page_limit!r}, "
            f"max_retries={self.max_retries!r})"
        )

    def redacted_summary(self) -> dict[str, object]:
        """Return safe diagnostic metadata with all credential material redacted."""
        return {
            "property_code": self.property_code,
            "ga4_property_id": self.ga4_property_id,
            "display_name": self.display_name,
            "time_zone": self.time_zone,
            "currency_code": self.currency_code,
            "eligible_source_codes": list(self.eligible_source_codes),
            "item_id_strategy": self.item_id_strategy,
            "has_credentials_path": bool(self.credentials_path),
            "has_credentials_json": bool(self.credentials_json),
            "timeout_seconds": self.timeout_seconds,
            "page_limit": self.page_limit,
        }


@dataclass(frozen=True, slots=True)
class Ga4CompatibilityResult:
    """Result of GA4 Data API checkCompatibility for requested dimensions and metrics."""

    compatible: bool
    incompatible_dimensions: tuple[str, ...]
    incompatible_metrics: tuple[str, ...]
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class Ga4ReportRow:
    """Single parsed row from a GA4 Data API v1beta runReport response."""

    report_date: date
    item_id: str
    item_variant: str | None
    items_viewed: int
    items_added_to_cart: int
    items_purchased: int
    item_revenue: Decimal


@dataclass(frozen=True, slots=True)
class Ga4ReportPage:
    """Single paginated GA4 Data API v1beta runReport response page."""

    rows: tuple[Ga4ReportRow, ...]
    row_count: int
    is_sampled: bool
    sampling_metadatas: tuple[dict[str, object], ...]
    data_loss_from_other_row: bool
    empty_reason: str | None
    metadata_currency_code: str | None
    metadata_time_zone: str | None


@dataclass(frozen=True, slots=True)
class Ga4SyncResult:
    """Outcome summary of syncing a live GA4 Data API v1beta report window."""

    property_code: str
    ga4_property_id: str
    date_start: date
    date_end: date
    report_definition: str
    rows_fetched: int
    total_row_count: int
    import_summary: Ga4ImportSummary


class Ga4AccessTokenProvider(Protocol):
    """Port for obtaining read-only OAuth2 bearer tokens for GA4 Data API calls."""

    def get_access_token(self) -> str:
        """Return a valid OAuth2 access token scoped to analytics.readonly."""
        ...


class Ga4DataApiClient(Protocol):
    """Port for read-only GA4 Data API v1beta compatibility and report retrieval."""

    async def check_compatibility(
        self,
        *,
        ga4_property_id: str,
        dimensions: Sequence[str],
        metrics: Sequence[str],
    ) -> Ga4CompatibilityResult:
        """Verify that requested dimensions and metrics are compatible on the property."""
        ...

    async def run_report_page(
        self,
        *,
        ga4_property_id: str,
        date_start: date,
        date_end: date,
        dimensions: Sequence[str],
        metrics: Sequence[str],
        limit: int,
        offset: int,
        currency_code: str | None = None,
    ) -> Ga4ReportPage:
        """Fetch a single paginated slice of a GA4 item report."""
        ...
