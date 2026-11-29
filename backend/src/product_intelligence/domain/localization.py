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
    """Authoritative primary-language (es) product permalink for snapshot validation."""

    external_id: str
    wpml_trid: str
    permalink: str
    post_status: str


@dataclass(frozen=True, slots=True)
class VerifiedTranslationEntry:
    """Authoritative localized URL identity tied to a primary Spanish simple product."""

    primary_external_id: str
    wpml_trid: str
    language_code: str
    localized_post_id: str
    localized_permalink: str
    localized_post_status: str
    alias_type: LocalizationAliasType
    verification_method: str
    provenance: str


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


class LocalizationSyncRepository(Protocol):
    """Persistence port for transactional localization snapshot synchronization."""

    async def sync_localization_snapshot(
        self,
        snapshot: LocalizationSnapshot,
        *,
        dry_run: bool = False,
    ) -> LocalizationSyncSummary:
        """Validate, upsert, and (if complete) safely deactivate stale aliases atomically."""
        ...
