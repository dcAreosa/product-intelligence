"""Application service for repeatable WooCommerce/WPML localization snapshot sync."""

from __future__ import annotations

import csv
import json
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal, cast

from pydantic import BaseModel, Field, ValidationError, model_validator

from product_intelligence.domain.gsc import GscValidationError
from product_intelligence.domain.localization import (
    DEFAULT_WPML_PRODUCT_PREFIXES,
    LocalizationAliasType,
    LocalizationSnapshot,
    LocalizationSnapshotMode,
    LocalizationSyncRepository,
    LocalizationSyncSummary,
    PrimaryProductPermalinkEntry,
    RestLocalizationSyncReport,
    VerifiedTranslationEntry,
)
from product_intelligence.domain.sync import SyncExecutionFence
from product_intelligence.domain.woocommerce import (
    WooCommerceBatchProductClient,
    WooCommerceTransportError,
)


class _PrimaryEntrySchema(BaseModel):
    external_id: str = Field(min_length=1, max_length=128)
    wpml_trid: str | None = Field(default=None, max_length=64)
    permalink: str = Field(min_length=1, max_length=2048)
    post_status: str = Field(min_length=1, max_length=32)


class _TranslationEntrySchema(BaseModel):
    primary_external_id: str = Field(min_length=1, max_length=128)
    wpml_trid: str | None = Field(default=None, max_length=64)
    language_code: str = Field(min_length=1, max_length=16)
    localized_post_id: str = Field(min_length=1, max_length=128)
    localized_permalink: str = Field(min_length=1, max_length=2048)
    localized_post_status: str = Field(min_length=1, max_length=32)
    alias_type: LocalizationAliasType
    verification_method: str = Field(min_length=1, max_length=64)
    provenance: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def _validate_trid_for_provenance(self) -> _TranslationEntrySchema:
        if self.verification_method in (
            "wpml_trid_db_snapshot",
            "wpml_display_as_translated_db",
        ) and (not self.wpml_trid or not self.wpml_trid.strip()):
            raise ValueError(
                f"wpml_trid is required when verification_method={self.verification_method!r}."
            )
        return self


class _LocalizationSnapshotSchema(BaseModel):
    schema_version: Literal[1]
    source_code: str = Field(min_length=1, max_length=64)
    snapshot_id: str = Field(min_length=1, max_length=128)
    snapshot_mode: LocalizationSnapshotMode
    allowed_hosts: list[str] = Field(min_length=1)
    primary_language: str = Field(default="es", min_length=1, max_length=16)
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
        fence: SyncExecutionFence | None = None,
    ) -> LocalizationSyncSummary:
        """Validate and persist (or dry-run preview) a versioned LocalizationSnapshot."""
        if fence is not None:
            return await self._repository.sync_localization_snapshot(
                snapshot, dry_run=dry_run, fence=fence
            )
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
            primary_language=parsed.primary_language,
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

    async def sync_from_woocommerce_rest(
        self,
        *,
        woo_client: WooCommerceBatchProductClient,
        source_code: str,
        snapshot_id: str,
        snapshot_mode: LocalizationSnapshotMode,
        allowed_hosts: Sequence[str],
        primary_language: str = "es",
        base_url: str | None = None,
        batch_size: int = 100,
        sample_limit: int | None = None,
        display_as_translated_languages: Sequence[str] = (),
        lang_product_prefixes: Mapping[str, str] | None = None,
        dry_run: bool = False,
        fence: SyncExecutionFence | None = None,
    ) -> RestLocalizationSyncReport:
        """Acquire verified localized product URLs via batched WooCommerce/WPML REST calls."""
        if batch_size < 1 or batch_size > 100:
            raise GscValidationError("batch_size must be between 1 and 100.")
        if snapshot_mode == "complete" and sample_limit is not None:
            raise GscValidationError(
                "sample_limit cannot be combined with snapshot_mode='complete'."
            )

        primary_lang = primary_language.strip().lower()
        if not primary_lang:
            raise GscValidationError("primary_language must not be blank.")

        acq_t0 = time.perf_counter()
        seeds = await self._repository.list_primary_products_for_localization(
            source_code,
            primary_language=primary_lang,
            limit=sample_limit if snapshot_mode == "partial" else None,
        )

        primary_entries: list[PrimaryProductPermalinkEntry] = []
        primary_by_ext_id: dict[str, PrimaryProductPermalinkEntry] = {}
        # Map (target_lang, trans_post_id) -> primary_external_id
        requested_by_lang: dict[str, dict[str, str]] = defaultdict(dict)
        claimed_trans_ids: dict[str, str] = {}
        conflicting_relationships: list[str] = []
        relationships_discovered = 0

        for seed in seeds:
            if seed.permalink:
                entry = PrimaryProductPermalinkEntry(
                    external_id=seed.external_id,
                    wpml_trid=None,
                    permalink=seed.permalink,
                    post_status=seed.status,
                )
                primary_entries.append(entry)
                primary_by_ext_id[seed.external_id] = entry

            for lang_raw, trans_id_raw in seed.translations_map.items():
                lang = lang_raw.strip().lower()
                trans_id = trans_id_raw.strip()
                if not lang or not trans_id or lang == primary_lang:
                    continue
                relationships_discovered += 1
                prior_owner = claimed_trans_ids.get(trans_id)
                if prior_owner is not None and prior_owner != seed.external_id:
                    conflicting_relationships.append(
                        f"translation_id={trans_id} ({lang}) claimed by multiple primaries: "
                        f"{prior_owner} and {seed.external_id}"
                    )
                    # Remove ambiguous claim so neither primary receives it
                    for lang_bucket in requested_by_lang.values():
                        lang_bucket.pop(trans_id, None)
                    continue
                claimed_trans_ids[trans_id] = seed.external_id
                requested_by_lang[lang][trans_id] = seed.external_id

        requested_total = sum(len(bucket) for bucket in requested_by_lang.values())
        returned_total = 0
        batches_executed = 0
        failed_batches = 0
        missing_or_unresolved: list[str] = []
        unpublished_count = 0
        validated_translations: list[VerifiedTranslationEntry] = []
        langs_present_by_primary: dict[str, set[str]] = defaultdict(set)

        for target_lang in sorted(requested_by_lang.keys()):
            id_to_primary = requested_by_lang[target_lang]
            ordered_ids = sorted(id_to_primary.keys())
            for offset in range(0, len(ordered_ids), batch_size):
                batch_ids = ordered_ids[offset : offset + batch_size]
                batches_executed += 1
                try:
                    batch_items = await woo_client.fetch_products_by_ids(
                        post_ids=batch_ids,
                        language=target_lang,
                    )
                except WooCommerceTransportError as exc:
                    failed_batches += 1
                    conflicting_relationships.append(
                        f"batch_error lang={target_lang} offset={offset}: {exc}"
                    )
                    missing_or_unresolved.extend(batch_ids)
                    continue

                seen_in_batch: set[str] = set()
                for item in batch_items:
                    raw_id = item.get("id")
                    item_id = str(raw_id).strip() if raw_id is not None else ""
                    if not item_id or item_id not in id_to_primary:
                        conflicting_relationships.append(
                            f"unexpected_id={item_id!r} returned in lang={target_lang} batch"
                        )
                        continue
                    seen_in_batch.add(item_id)
                    returned_total += 1
                    expected_primary_id = id_to_primary[item_id]

                    # Validate returned language matches requested target_lang
                    raw_lang = item.get("lang")
                    returned_lang = str(raw_lang).strip().lower() if raw_lang is not None else ""
                    if returned_lang != target_lang:
                        conflicting_relationships.append(
                            f"lang_mismatch post={item_id}: expected={target_lang}, "
                            f"returned={returned_lang!r} (primary={expected_primary_id})"
                        )
                        continue

                    # Validate reciprocal translation map points back to expected primary
                    raw_recip = item.get("translations")
                    if isinstance(raw_recip, dict):
                        recip_dict = cast(dict[object, object], raw_recip)
                        recip_primary = recip_dict.get(primary_lang)
                        recip_primary_str = (
                            str(recip_primary).strip() if recip_primary is not None else ""
                        )
                        if recip_primary_str != expected_primary_id:
                            conflicting_relationships.append(
                                f"reciprocal_mismatch post={item_id} ({target_lang}): "
                                f"expected primary={expected_primary_id}, "
                                f"returned translations[{primary_lang!r}]={recip_primary_str!r}"
                            )
                            continue

                    raw_status = item.get("status")
                    item_status = str(raw_status).strip().lower() if raw_status is not None else ""
                    # Record language presence regardless of publication status so display fallback
                    # is NEVER inferred merely because a translation is draft/private/trashed.
                    langs_present_by_primary[expected_primary_id].add(target_lang)
                    if item_status != "publish":
                        unpublished_count += 1
                        continue

                    raw_permalink = item.get("permalink")
                    permalink = str(raw_permalink).strip() if raw_permalink is not None else ""
                    if not permalink:
                        conflicting_relationships.append(
                            f"missing_permalink post={item_id} ({target_lang}, "
                            f"primary={expected_primary_id})"
                        )
                        continue

                    validated_translations.append(
                        VerifiedTranslationEntry(
                            primary_external_id=expected_primary_id,
                            wpml_trid=None,
                            language_code=target_lang,
                            localized_post_id=item_id,
                            localized_permalink=permalink,
                            localized_post_status=item_status,
                            alias_type="wpml_translation",
                            verification_method="wcml_rest_translations",
                            provenance=(
                                f"wcml_rest:{primary_lang}:{expected_primary_id}:post:{item_id}"
                            ),
                        )
                    )

                for req_id in batch_ids:
                    if req_id not in seen_in_batch:
                        missing_or_unresolved.append(req_id)

        acquisition_complete = (
            failed_batches == 0
            and len(missing_or_unresolved) == 0
            and len(conflicting_relationships) == 0
        )
        acq_duration = round(time.perf_counter() - acq_t0, 3)

        # Complete-snapshot fail-closed safety: never run stale-alias deactivation if
        # acquisition failed, had ANY unresolved IDs, or encountered conflicts.
        if snapshot_mode == "complete" and not acquisition_complete:
            reason_parts: list[str] = []
            if failed_batches > 0:
                reason_parts.append(f"{failed_batches} failed API batch(es)")
            if missing_or_unresolved:
                reason_parts.append(f"{len(missing_or_unresolved)} unresolved translation ID(s)")
            if conflicting_relationships:
                reason_parts.append(
                    f"{len(conflicting_relationships)} conflicting translation relationship(s)"
                )
            return RestLocalizationSyncReport(
                source_code=source_code,
                primary_language=primary_lang,
                snapshot_id=snapshot_id,
                snapshot_mode=snapshot_mode,
                dry_run=dry_run,
                status="aborted_incomplete",
                primary_products_inspected=len(seeds),
                translation_relationships_discovered=relationships_discovered,
                requested_translation_ids=requested_total,
                returned_translation_ids=returned_total,
                api_batches_executed=batches_executed,
                failed_batches=failed_batches,
                missing_or_unresolved_ids=tuple(missing_or_unresolved),
                unpublished_translations=unpublished_count,
                validated_translations=len(validated_translations),
                conflicting_relationships=tuple(conflicting_relationships),
                acquisition_complete=False,
                acquisition_duration_seconds=acq_duration,
                persistence_duration_seconds=0.0,
                sync_summary=None,
                error_summary=(
                    "Refusing complete localization persistence due to incomplete/conflicting "
                    f"REST acquisition: {', '.join(reason_parts)}."
                ),
            )

        # Explicit opt-in display-as-translated fallback ONLY when configured by operator.
        if display_as_translated_languages:
            prefixes = (
                lang_product_prefixes
                if lang_product_prefixes is not None
                else DEFAULT_WPML_PRODUCT_PREFIXES
            )
            cleaned_base = (base_url or "").rstrip("/")
            if not cleaned_base:
                raise GscValidationError(
                    "base_url is required when display_as_translated_languages is configured."
                )
            for lang_raw in display_as_translated_languages:
                fb_lang = lang_raw.strip().lower()
                prefix = prefixes.get(fb_lang)
                if not prefix or fb_lang == primary_lang:
                    continue
                for primary_id, primary in primary_by_ext_id.items():
                    if fb_lang in langs_present_by_primary.get(primary_id, set()):
                        continue
                    if primary.post_status != "publish":
                        continue
                    primary_slug = primary.permalink.rstrip("/").rsplit("/", 1)[-1]
                    if not primary_slug:
                        continue
                    validated_translations.append(
                        VerifiedTranslationEntry(
                            primary_external_id=primary_id,
                            wpml_trid=None,
                            language_code=fb_lang,
                            localized_post_id=primary_id,
                            localized_permalink=f"{cleaned_base}{prefix}{primary_slug}/",
                            localized_post_status=primary.post_status,
                            alias_type="wpml_display_fallback",
                            verification_method="wcml_rest_display_fallback_configured",
                            provenance=(
                                f"wcml_rest:{primary_lang}:{primary_id}:fallback:{fb_lang}"
                            ),
                        )
                    )

        snapshot = LocalizationSnapshot(
            schema_version=1,
            source_code=source_code,
            snapshot_id=snapshot_id,
            snapshot_mode=snapshot_mode,
            allowed_hosts=tuple(allowed_hosts),
            primary_products=tuple(primary_entries),
            translations=tuple(validated_translations),
            primary_language=primary_lang,
        )

        persist_t0 = time.perf_counter()
        summary = await self.sync_snapshot(snapshot, dry_run=dry_run, fence=fence)
        persist_duration = round(time.perf_counter() - persist_t0, 3)

        return RestLocalizationSyncReport(
            source_code=source_code,
            primary_language=primary_lang,
            snapshot_id=snapshot_id,
            snapshot_mode=snapshot_mode,
            dry_run=dry_run,
            status="succeeded" if summary.status == "succeeded" else "failed",
            primary_products_inspected=len(seeds),
            translation_relationships_discovered=relationships_discovered,
            requested_translation_ids=requested_total,
            returned_translation_ids=returned_total,
            api_batches_executed=batches_executed,
            failed_batches=failed_batches,
            missing_or_unresolved_ids=tuple(missing_or_unresolved),
            unpublished_translations=unpublished_count,
            validated_translations=len(validated_translations),
            conflicting_relationships=tuple(conflicting_relationships),
            acquisition_complete=acquisition_complete,
            acquisition_duration_seconds=acq_duration,
            persistence_duration_seconds=persist_duration,
            sync_summary=summary,
            error_summary=summary.error_summary,
        )
