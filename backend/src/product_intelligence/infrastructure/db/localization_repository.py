"""Transactional PostgreSQL repository for versioned localization snapshot sync."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from typing import cast

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from product_intelligence.domain.gsc import (
    GscConflictError,
    GscNotFoundError,
    GscValidationError,
    normalize_url_for_store,
)
from product_intelligence.domain.localization import (
    LOCALIZATION_SNAPSHOT_SCHEMA_VERSION,
    LocalizationSnapshot,
    LocalizationSyncRepository,
    LocalizationSyncSummary,
    SourceProductLocalizationSeed,
    VerifiedTranslationEntry,
)
from product_intelligence.domain.sync import SyncExecutionFence
from product_intelligence.infrastructure.db.models import (
    LocalizationSyncRunModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.sync_fencing import verify_execution_fence

_MANAGED_ALIAS_TYPES = frozenset({"wpml_translation", "wpml_display_fallback"})


def _utc_now() -> datetime:
    return datetime.now(UTC)


class SqlAlchemyLocalizationSyncRepository(LocalizationSyncRepository):
    """Atomic, conflict-safe repository for WooCommerce/WPML localization snapshots."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def list_primary_products_for_localization(
        self,
        source_code: str,
        *,
        primary_language: str,
        limit: int | None = None,
    ) -> tuple[SourceProductLocalizationSeed, ...]:
        """Return active primary simple products with their persisted translation maps."""
        lang_norm = primary_language.strip().lower()
        async with self._session_factory() as session:
            source_system = await session.scalar(
                select(SourceSystemModel).where(SourceSystemModel.code == source_code)
            )
            if source_system is None:
                raise GscNotFoundError(f"Source system '{source_code}' does not exist.")

            stmt = (
                select(SourceProductModel)
                .where(
                    SourceProductModel.source_system_id == source_system.id,
                    SourceProductModel.is_active.is_(True),
                    SourceProductModel.product_type == "simple",
                    func.lower(SourceProductModel.language_code) == lang_norm,
                )
                .order_by(SourceProductModel.id.asc())
            )
            if limit is not None:
                stmt = stmt.limit(limit)

            rows = (await session.scalars(stmt)).all()

        seeds: list[SourceProductLocalizationSeed] = []
        for row in rows:
            raw_translations: dict[str, str] = {}
            t_map = row.raw_payload.get("translations")
            if isinstance(t_map, dict):
                typed_map = cast(dict[object, object], t_map)
                for k, v in typed_map.items():
                    lang_key = str(k).strip().lower()
                    val_str = str(v).strip() if v is not None else ""
                    if lang_key and val_str:
                        raw_translations[lang_key] = val_str
            seeds.append(
                SourceProductLocalizationSeed(
                    external_id=row.external_id,
                    permalink=row.permalink,
                    status=row.status,
                    language_code=(row.language_code or lang_norm).strip().lower(),
                    translations_map=raw_translations,
                )
            )
        return tuple(seeds)

    async def sync_localization_snapshot(
        self,
        snapshot: LocalizationSnapshot,
        *,
        dry_run: bool = False,
        fence: SyncExecutionFence | None = None,
    ) -> LocalizationSyncSummary:
        """Validate, upsert, and (if complete) safely deactivate stale aliases atomically."""
        if snapshot.schema_version != LOCALIZATION_SNAPSHOT_SCHEMA_VERSION:
            raise GscValidationError(
                f"Unsupported localization snapshot schema_version={snapshot.schema_version}."
            )
        allowed_hosts = frozenset(h.lower().strip() for h in snapshot.allowed_hosts if h.strip())
        if not allowed_hosts:
            raise GscValidationError("LocalizationSnapshot.allowed_hosts must not be empty.")

        async with self._session_factory() as session:
            source_system = await session.scalar(
                select(SourceSystemModel).where(SourceSystemModel.code == snapshot.source_code)
            )
            if source_system is None:
                raise GscNotFoundError(f"Source system '{snapshot.source_code}' does not exist.")
            source_system_id = source_system.id

        try:
            return await self._apply_snapshot_tx(
                source_system_id=source_system_id,
                snapshot=snapshot,
                allowed_hosts=allowed_hosts,
                dry_run=dry_run,
                fence=fence,
            )
        except (GscConflictError, GscValidationError) as exc:
            if not dry_run:
                await self._record_failed_run(
                    source_system_id=source_system_id,
                    snapshot=snapshot,
                    error_summary=str(exc),
                    conflicted=1 if isinstance(exc, GscConflictError) else 0,
                )
            raise

    async def _record_failed_run(
        self,
        *,
        source_system_id: int,
        snapshot: LocalizationSnapshot,
        error_summary: str,
        conflicted: int = 0,
    ) -> None:
        async with self._session_factory() as session, session.begin():
            now = _utc_now()
            session.add(
                LocalizationSyncRunModel(
                    source_system_id=source_system_id,
                    snapshot_id=snapshot.snapshot_id,
                    schema_version=snapshot.schema_version,
                    snapshot_mode=snapshot.snapshot_mode,
                    status="failed",
                    primary_validated=0,
                    primary_missing=0,
                    records_total=len(snapshot.translations),
                    records_conflicted=conflicted,
                    error_summary=error_summary,
                    started_at=now,
                    finished_at=now,
                )
            )

    async def _apply_snapshot_tx(
        self,
        *,
        source_system_id: int,
        snapshot: LocalizationSnapshot,
        allowed_hosts: frozenset[str],
        dry_run: bool = False,
        fence: SyncExecutionFence | None = None,
    ) -> LocalizationSyncSummary:
        async with self._session_factory() as session, session.begin():
            if not dry_run:
                await verify_execution_fence(session, fence)
                await session.execute(
                    text("SELECT pg_advisory_xact_lock(4, :lock_id)"),
                    {"lock_id": int(source_system_id)},
                )
            started_at = _utc_now()
            run = LocalizationSyncRunModel(
                source_system_id=source_system_id,
                snapshot_id=snapshot.snapshot_id,
                schema_version=snapshot.schema_version,
                snapshot_mode=snapshot.snapshot_mode,
                status="running",
                records_total=len(snapshot.translations),
                started_at=started_at,
            )
            session.add(run)
            await session.flush()

            sp_rows = (
                await session.scalars(
                    select(SourceProductModel).where(
                        SourceProductModel.source_system_id == source_system_id
                    )
                )
            ).all()
            ext_to_sp = {sp.external_id: sp for sp in sp_rows}

            # 1. Validate Spanish primary permalinks
            primary_validated = 0
            primary_missing = 0
            seen_primary_ext_ids: set[str] = set()
            for entry in snapshot.primary_products:
                seen_primary_ext_ids.add(entry.external_id)
                sp = ext_to_sp.get(entry.external_id)
                if sp is None or not sp.permalink:
                    primary_missing += 1
                    continue
                sp_norm = normalize_url_for_store(sp.permalink, allowed_hosts=allowed_hosts)
                snap_norm = normalize_url_for_store(entry.permalink, allowed_hosts=allowed_hosts)
                if (
                    sp_norm.host_allowed
                    and snap_norm.host_allowed
                    and sp_norm.normalized_path == snap_norm.normalized_path
                ):
                    primary_validated += 1
                else:
                    primary_missing += 1

            # Enforce complete-snapshot safety: cannot deactivate stale aliases if primary catalog
            # coverage is incomplete relative to active primary-language simple products in DB.
            if snapshot.snapshot_mode == "complete":
                primary_lang = snapshot.primary_language.strip().lower() or "es"
                active_primary_simple_ids = {
                    sp.external_id
                    for sp in sp_rows
                    if sp.is_active
                    and sp.product_type == "simple"
                    and (sp.language_code or "").lower() == primary_lang
                }
                missing_from_snapshot = active_primary_simple_ids - seen_primary_ext_ids
                if missing_from_snapshot:
                    raise GscValidationError(
                        f"Refusing complete localization sync: {len(missing_from_snapshot)} "
                        f"active '{primary_lang}' simple product(s) missing from "
                        f"primary_products snapshot."
                    )

            # 2. Normalize and validate incoming translation aliases
            skipped = 0
            incoming_targets_by_path: dict[str, set[int]] = defaultdict(set)
            validated_items: list[tuple[str, str, int, VerifiedTranslationEntry]] = []

            for tr in snapshot.translations:
                sp = ext_to_sp.get(tr.primary_external_id)
                if sp is None:
                    skipped += 1
                    continue
                norm = normalize_url_for_store(tr.localized_permalink, allowed_hosts=allowed_hosts)
                if not norm.host_allowed:
                    skipped += 1
                    continue
                incoming_targets_by_path[norm.normalized_path].add(sp.id)
                validated_items.append((norm.normalized_path, norm.raw_url, sp.id, tr))

            conflicts = [
                path for path, targets in incoming_targets_by_path.items() if len(targets) > 1
            ]
            if conflicts:
                raise GscConflictError(
                    f"Localization snapshot conflict: {len(conflicts)} normalized path(s) "
                    f"map to multiple primary products, e.g. {conflicts[0]!r}."
                )

            # Deduplicate identical (normalized_path, sp_id) within incoming snapshot
            deduped_incoming: dict[tuple[str, int], tuple[str, VerifiedTranslationEntry]] = {}
            for norm_path, ref_url, sp_id, tr in validated_items:
                deduped_incoming[(norm_path, sp_id)] = (ref_url, tr)

            existing_models = (
                await session.scalars(
                    select(SourceProductUrlAliasModel).where(
                        SourceProductUrlAliasModel.source_system_id == source_system_id
                    )
                )
            ).all()
            existing_by_key = {(m.normalized_path, m.source_product_id): m for m in existing_models}
            existing_by_path: dict[str, list[SourceProductUrlAliasModel]] = defaultdict(list)
            for model in existing_models:
                existing_by_path[model.normalized_path].append(model)

            # Reject any URL ownership reassignment across different source products (including
            # inactive historical aliases) in both complete and partial modes.
            for (norm_path, sp_id), _ in deduped_incoming.items():
                for existing_same_path in existing_by_path.get(norm_path, []):
                    if existing_same_path.source_product_id != sp_id:
                        raise GscConflictError(
                            f"URL ownership conflict for path '{norm_path}': previously bound to "
                            f"source_product_id={existing_same_path.source_product_id} "
                            f"(active={existing_same_path.is_active}), cannot reassign to {sp_id}."
                        )

            created = 0
            updated = 0
            unchanged = 0
            for (norm_path, sp_id), (ref_url, tr_obj) in deduped_incoming.items():
                tr = tr_obj  # VerifiedTranslationEntry
                existing = existing_by_key.get((norm_path, sp_id))
                if existing is None:
                    session.add(
                        SourceProductUrlAliasModel(
                            source_system_id=source_system_id,
                            source_product_id=sp_id,
                            normalized_path=norm_path,
                            reference_url=ref_url,
                            language_code=tr.language_code,  # type: ignore[attr-defined]
                            alias_type=tr.alias_type,  # type: ignore[attr-defined]
                            provenance=tr.provenance,  # type: ignore[attr-defined]
                            wpml_trid=tr.wpml_trid,  # type: ignore[attr-defined]
                            localized_post_id=tr.localized_post_id,  # type: ignore[attr-defined]
                            localized_post_status=tr.localized_post_status,  # type: ignore[attr-defined]
                            snapshot_id=snapshot.snapshot_id,
                            verification_method=tr.verification_method,  # type: ignore[attr-defined]
                            is_active=True,
                        )
                    )
                    created += 1
                else:
                    changed = (
                        existing.reference_url != ref_url
                        or existing.language_code != tr.language_code  # type: ignore[attr-defined]
                        or existing.alias_type != tr.alias_type  # type: ignore[attr-defined]
                        or existing.provenance != tr.provenance  # type: ignore[attr-defined]
                        or existing.wpml_trid != tr.wpml_trid  # type: ignore[attr-defined]
                        or existing.localized_post_id != tr.localized_post_id  # type: ignore[attr-defined]
                        or existing.localized_post_status != tr.localized_post_status  # type: ignore[attr-defined]
                        or existing.verification_method != tr.verification_method  # type: ignore[attr-defined]
                        or not existing.is_active
                    )
                    if changed:
                        existing.reference_url = ref_url
                        existing.language_code = tr.language_code  # type: ignore[attr-defined]
                        existing.alias_type = tr.alias_type  # type: ignore[attr-defined]
                        existing.provenance = tr.provenance  # type: ignore[attr-defined]
                        existing.wpml_trid = tr.wpml_trid  # type: ignore[attr-defined]
                        existing.localized_post_id = tr.localized_post_id  # type: ignore[attr-defined]
                        existing.localized_post_status = tr.localized_post_status  # type: ignore[attr-defined]
                        existing.snapshot_id = snapshot.snapshot_id
                        existing.verification_method = tr.verification_method  # type: ignore[attr-defined]
                        existing.is_active = True
                        updated += 1
                    else:
                        unchanged += 1

            # 3. Safe stale-alias deactivation ONLY on complete snapshots, preserving historical
            deactivated = 0
            if snapshot.snapshot_mode == "complete":
                for key, model in existing_by_key.items():
                    if (
                        model.is_active
                        and model.alias_type in _MANAGED_ALIAS_TYPES
                        and key not in deduped_incoming
                    ):
                        model.is_active = False
                        model.snapshot_id = snapshot.snapshot_id
                        deactivated += 1

            finished_at = _utc_now()
            run.status = "succeeded"
            run.primary_validated = primary_validated
            run.primary_missing = primary_missing
            run.records_created = created
            run.records_updated = updated
            run.records_unchanged = unchanged
            run.records_deactivated = deactivated
            run.records_skipped = skipped
            run.records_conflicted = 0
            run.finished_at = finished_at

            await session.flush()
            summary = LocalizationSyncSummary(
                run_id=0 if dry_run else run.id,
                source_code=snapshot.source_code,
                snapshot_id=snapshot.snapshot_id,
                snapshot_mode=snapshot.snapshot_mode,
                status="succeeded",
                primary_validated=primary_validated,
                primary_missing=primary_missing,
                records_total=len(snapshot.translations),
                records_created=created,
                records_updated=updated,
                records_unchanged=unchanged,
                records_deactivated=deactivated,
                records_skipped=skipped,
                records_conflicted=0,
                dry_run=dry_run,
            )
            if dry_run:
                await session.rollback()
            return summary
