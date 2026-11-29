"""Application service for repeatable WooCommerce/WPML localization snapshot sync."""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from product_intelligence.domain.gsc import GscValidationError
from product_intelligence.domain.localization import (
    DEFAULT_WPML_PRODUCT_PREFIXES,
    LocalizationAliasType,
    LocalizationSnapshot,
    LocalizationSnapshotMode,
    LocalizationSyncRepository,
    LocalizationSyncSummary,
    PrimaryProductPermalinkEntry,
    VerifiedTranslationEntry,
)


class _PrimaryEntrySchema(BaseModel):
    external_id: str = Field(min_length=1, max_length=128)
    wpml_trid: str = Field(min_length=1, max_length=64)
    permalink: str = Field(min_length=1, max_length=2048)
    post_status: str = Field(min_length=1, max_length=32)


class _TranslationEntrySchema(BaseModel):
    primary_external_id: str = Field(min_length=1, max_length=128)
    wpml_trid: str = Field(min_length=1, max_length=64)
    language_code: str = Field(min_length=1, max_length=16)
    localized_post_id: str = Field(min_length=1, max_length=128)
    localized_permalink: str = Field(min_length=1, max_length=2048)
    localized_post_status: str = Field(min_length=1, max_length=32)
    alias_type: LocalizationAliasType
    verification_method: str = Field(min_length=1, max_length=64)
    provenance: str = Field(min_length=1, max_length=128)


class _LocalizationSnapshotSchema(BaseModel):
    schema_version: Literal[1]
    source_code: str = Field(min_length=1, max_length=64)
    snapshot_id: str = Field(min_length=1, max_length=128)
    snapshot_mode: LocalizationSnapshotMode
    allowed_hosts: list[str] = Field(min_length=1)
    primary_products: list[_PrimaryEntrySchema]
    translations: list[_TranslationEntrySchema]


class LocalizationSyncService:
    """Orchestrates versioned, conflict-safe multilingual identity synchronization."""

    def __init__(self, repository: LocalizationSyncRepository) -> None:
        self._repository = repository

    async def sync_snapshot(
        self,
        snapshot: LocalizationSnapshot,
        *,
        dry_run: bool = False,
    ) -> LocalizationSyncSummary:
        """Validate and persist (or dry-run preview) a versioned LocalizationSnapshot."""
        return await self._repository.sync_localization_snapshot(snapshot, dry_run=dry_run)

    async def sync_from_json_file(
        self,
        snapshot_path: Path,
        *,
        dry_run: bool = False,
    ) -> LocalizationSyncSummary:
        """Load, schema-validate, and sync a versioned localization snapshot JSON file."""
        try:
            raw: object = json.loads(snapshot_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise GscValidationError(
                f"Failed to read localization snapshot '{snapshot_path}': {exc}"
            ) from exc

        try:
            parsed = _LocalizationSnapshotSchema.model_validate(raw)
        except ValidationError as exc:
            raise GscValidationError(
                f"Localization snapshot validation failed: {exc.errors()[0]['msg']}"
            ) from exc

        snapshot = LocalizationSnapshot(
            schema_version=parsed.schema_version,
            source_code=parsed.source_code,
            snapshot_id=parsed.snapshot_id,
            snapshot_mode=parsed.snapshot_mode,
            allowed_hosts=tuple(parsed.allowed_hosts),
            primary_products=tuple(
                PrimaryProductPermalinkEntry(
                    external_id=p.external_id,
                    wpml_trid=p.wpml_trid,
                    permalink=p.permalink,
                    post_status=p.post_status,
                )
                for p in parsed.primary_products
            ),
            translations=tuple(
                VerifiedTranslationEntry(
                    primary_external_id=t.primary_external_id,
                    wpml_trid=t.wpml_trid,
                    language_code=t.language_code,
                    localized_post_id=t.localized_post_id,
                    localized_permalink=t.localized_permalink,
                    localized_post_status=t.localized_post_status,
                    alias_type=t.alias_type,
                    verification_method=t.verification_method,
                    provenance=t.provenance,
                )
                for t in parsed.translations
            ),
        )
        return await self.sync_snapshot(snapshot, dry_run=dry_run)

    async def sync_from_wpml_tsv(
        self,
        *,
        source_code: str,
        snapshot_id: str,
        snapshot_mode: LocalizationSnapshotMode,
        allowed_hosts: Sequence[str],
        base_url: str,
        translations_tsv_path: Path,
        primary_tsv_path: Path | None = None,
        display_as_translated_languages: Sequence[str] = (),
        lang_product_prefixes: Mapping[str, str] | None = None,
        dry_run: bool = False,
    ) -> LocalizationSyncSummary:
        """Build a coherent LocalizationSnapshot from read-only WPML TSV exports and sync it."""
        if not translations_tsv_path.is_file():
            raise GscValidationError(
                f"WPML translations TSV does not exist: {translations_tsv_path}"
            )

        prefixes = (
            lang_product_prefixes
            if lang_product_prefixes is not None
            else DEFAULT_WPML_PRODUCT_PREFIXES
        )
        primary_prefix = prefixes.get("es", "/producto/")
        cleaned_base = base_url.rstrip("/")
        primary_entries: list[PrimaryProductPermalinkEntry] = []
        primary_by_ext_id: dict[str, PrimaryProductPermalinkEntry] = {}

        if primary_tsv_path is not None:
            if not primary_tsv_path.is_file():
                raise GscValidationError(f"WPML primary TSV does not exist: {primary_tsv_path}")
            with primary_tsv_path.open("r", encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle, delimiter="\t"):
                    ext_id = (row.get("es_post_id") or "").strip()
                    trid = (row.get("trid") or "").strip()
                    slug = (row.get("post_name") or "").strip()
                    status = (row.get("post_status") or "publish").strip()
                    if not ext_id or not trid or not slug:
                        continue
                    entry = PrimaryProductPermalinkEntry(
                        external_id=ext_id,
                        wpml_trid=trid,
                        permalink=f"{cleaned_base}{primary_prefix}{slug}/",
                        post_status=status,
                    )
                    primary_entries.append(entry)
                    primary_by_ext_id[ext_id] = entry

        translations: list[VerifiedTranslationEntry] = []
        langs_present_by_ext_id: dict[str, set[str]] = defaultdict(set)

        with translations_tsv_path.open("r", encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle, delimiter="\t"):
                es_id = (row.get("es_post_id") or "").strip()
                trid = (row.get("trid") or "").strip()
                lang = (row.get("language_code") or "").strip().lower()
                trans_id = (row.get("trans_post_id") or "").strip()
                slug = (row.get("post_name") or "").strip()
                status = (row.get("post_status") or "publish").strip()
                prefix = prefixes.get(lang)
                if not es_id or not trid or not prefix or not slug or lang == "es":
                    continue
                langs_present_by_ext_id[es_id].add(lang)
                translations.append(
                    VerifiedTranslationEntry(
                        primary_external_id=es_id,
                        wpml_trid=trid,
                        language_code=lang,
                        localized_post_id=trans_id or es_id,
                        localized_permalink=f"{cleaned_base}{prefix}{slug}/",
                        localized_post_status=status,
                        alias_type="wpml_translation",
                        verification_method="wpml_trid_db_snapshot",
                        provenance=f"wpml_trid:{trid}:post:{trans_id}",
                    )
                )

        # Narrowly scoped WPML display-as-translated fallback: ONLY when primary product is
        # authoritatively known and the target language has no translation in the trid group.
        for lang_raw in display_as_translated_languages:
            lang = lang_raw.strip().lower()
            prefix = prefixes.get(lang)
            if not prefix or lang == "es":
                continue
            for es_id, primary in primary_by_ext_id.items():
                if lang in langs_present_by_ext_id.get(es_id, set()):
                    continue
                if primary.post_status != "publish":
                    continue
                es_slug = primary.permalink.rstrip("/").rsplit("/", 1)[-1]
                translations.append(
                    VerifiedTranslationEntry(
                        primary_external_id=es_id,
                        wpml_trid=primary.wpml_trid,
                        language_code=lang,
                        localized_post_id=es_id,
                        localized_permalink=f"{cleaned_base}{prefix}{es_slug}/",
                        localized_post_status=primary.post_status,
                        alias_type="wpml_display_fallback",
                        verification_method="wpml_display_as_translated_db",
                        provenance=f"wpml_trid:{primary.wpml_trid}:fallback_from:{es_id}",
                    )
                )

        snapshot = LocalizationSnapshot(
            schema_version=1,
            source_code=source_code,
            snapshot_id=snapshot_id,
            snapshot_mode=snapshot_mode,
            allowed_hosts=tuple(allowed_hosts),
            primary_products=tuple(primary_entries),
            translations=tuple(translations),
        )
        return await self.sync_snapshot(snapshot, dry_run=dry_run)
