"""Versioned domain contracts for WooCommerce/WPML multilingual identity synchronization.

V1 Ownership Rule:
    Normalized URL paths are permanently bound to a single ``source_product_id`` per
    ``source_system_id`` (including inactive historical aliases) to prevent retroactive
    misattribution of historical GSC observations. Temporal URL ownership
    (``valid_from``/``valid_to`` intervals) is deferred as a future V2 extension.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, Protocol

from product_intelligence.domain.sync import SyncExecutionFence

LOCALIZATION_SNAPSHOT_SCHEMA_VERSION: int = 1

DEFAULT_WPML_PRODUCT_PREFIXES: Mapping[str, str] = MappingProxyType(
    {
        "es": "/producto/",
        "en": "/en/producto/",
        "it": "/it/producto/",
        "fr": "/fr/produit/",
        "pt-pt": "/pt-pt/produto/",
    }
)
DEFAULT_LOCALIZED_PRODUCT_PATH_PREFIXES: tuple[str, ...] = tuple(
    DEFAULT_WPML_PRODUCT_PREFIXES.values()
)

LocalizationSnapshotMode = Literal["complete", "partial"]
LocalizationAliasType = Literal[
    "wpml_translation",
    "wpml_display_fallback",
    "historical_redirect",
    "canonical_alias",
]


@dataclass(frozen=True, slots=True)
class PrimaryProductPermalinkEntry:
    """Authoritative primary-language product permalink for snapshot validation."""

    external_id: str
    wpml_trid: str | None
    permalink: str
    post_status: str


@dataclass(frozen=True, slots=True)
class VerifiedTranslationEntry:
    """Authoritative localized URL identity tied to a primary simple product."""

    primary_external_id: str
    wpml_trid: str | None
    language_code: str
    localized_post_id: str
    localized_permalink: str
    localized_post_status: str
    alias_type: LocalizationAliasType
    verification_method: str
    provenance: str


@dataclass(frozen=True, slots=True)
class SourceProductLocalizationSeed:
    """Persisted primary source product metadata used to drive REST localization acquisition."""

    external_id: str
    permalink: str | None
    status: str
    language_code: str
    translations_map: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class LocalizationSnapshot:
    """Versioned, coherent snapshot of primary products and verified localized URLs."""

    schema_version: Literal[1]
    source_code: str
    snapshot_id: str
    snapshot_mode: LocalizationSnapshotMode
    allowed_hosts: tuple[str, ...]
    primary_products: tuple[PrimaryProductPermalinkEntry, ...]
    translations: tuple[VerifiedTranslationEntry, ...]
    primary_language: str = "es"


@dataclass(frozen=True, slots=True)
class LocalizationSyncSummary:
    """Audit outcome of synchronizing a versioned localization snapshot."""

    run_id: int
    source_code: str
    snapshot_id: str
    snapshot_mode: LocalizationSnapshotMode
    status: Literal["running", "succeeded", "failed"]
    primary_validated: int
    primary_missing: int
    records_total: int
    records_created: int
    records_updated: int
    records_unchanged: int
    records_deactivated: int
    records_skipped: int
    records_conflicted: int
    error_summary: str | None = None
    dry_run: bool = False


@dataclass(frozen=True, slots=True)
class RestLocalizationSyncReport:
    """Detailed operational report for automated WooCommerce/WPML REST localization sync."""

    source_code: str
    primary_language: str
    snapshot_id: str
    snapshot_mode: LocalizationSnapshotMode
    dry_run: bool
    status: Literal["succeeded", "aborted_incomplete", "failed"]
    primary_products_inspected: int
    translation_relationships_discovered: int
    requested_translation_ids: int
    returned_translation_ids: int
    api_batches_executed: int
    failed_batches: int
    missing_or_unresolved_ids: tuple[str, ...]
    unpublished_translations: int
    validated_translations: int
    conflicting_relationships: tuple[str, ...]
    acquisition_complete: bool
    acquisition_duration_seconds: float
    persistence_duration_seconds: float
    sync_summary: LocalizationSyncSummary | None = None
    error_summary: str | None = None


class LocalizationSyncRepository(Protocol):
    """Persistence port for transactional localization snapshot synchronization."""

    async def sync_localization_snapshot(
        self,
        snapshot: LocalizationSnapshot,
        *,
        dry_run: bool = False,
        fence: SyncExecutionFence | None = None,
    ) -> LocalizationSyncSummary:
        """Validate, upsert, and (if complete) safely deactivate stale aliases atomically."""
        ...

    async def list_primary_products_for_localization(
        self,
        source_code: str,
        *,
        primary_language: str,
        limit: int | None = None,
    ) -> tuple[SourceProductLocalizationSeed, ...]:
        """Return active primary simple products with their persisted translation maps."""
        ...
