"""Application service for metadata-only WooCommerce category hierarchy and tax-basis sync."""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import UTC, datetime

from product_intelligence.application.woocommerce_sync import WooCommerceSyncService
from product_intelligence.domain.categories import (
    NormalizedCategoryMetadata,
    PriceTaxBasis,
    SourceMetadataRepository,
    WooCommerceMetadataSyncReport,
    normalize_woocommerce_category,
    resolve_category_hierarchy,
)
from product_intelligence.domain.sync import SyncExecutionFence, SyncValidationError
from product_intelligence.domain.woocommerce import (
    WooCommerceMetadataClient,
    WooCommerceSourceConfig,
    WooCommerceSyncResult,
)


class WooCommerceMetadataSyncService:
    """Acquires authoritative WooCommerce category hierarchy and catalogue price tax basis.

    Operates independently of product ingestion runs so metadata-only updates never
    falsely alter product freshness timestamps or ``ingestion_runs``.
    """

    def __init__(
        self,
        repository: SourceMetadataRepository,
        client: WooCommerceMetadataClient,
    ) -> None:
        self._repository = repository
        self._client = client

    async def sync_metadata(
        self,
        config: WooCommerceSourceConfig,
        *,
        dry_run: bool = False,
        sync_categories: bool = True,
        sync_tax_basis: bool = True,
        per_page: int = 100,
        max_pages: int | None = None,
        explicit_price_tax_basis: PriceTaxBasis | None = None,
        explicit_price_tax_basis_provenance: str | None = None,
        allow_verified_flip: bool = False,
        fence: SyncExecutionFence | None = None,
    ) -> WooCommerceMetadataSyncReport:
        """Acquire category hierarchy and/or verified catalogue price tax basis for a source."""
        if per_page < 1 or per_page > 100:
            raise ValueError("per_page must be between 1 and 100.")
        if max_pages is not None and max_pages < 1:
            raise ValueError("max_pages must be >= 1 when specified.")

        now = datetime.now(UTC)
        pages_fetched = 0
        expected_total: int | None = None
        expected_total_pages: int | None = None
        pagination_complete = False
        categories_fetched = 0
        skip_reasons: Counter[str] = Counter()
        normalized_by_id: dict[str, NormalizedCategoryMetadata] = {}

        created_count = 0
        updated_count = 0
        unchanged_count = 0
        root_count = 0
        resolved_count = 0
        unresolved_parent_ids: tuple[str, ...] = ()
        missing_referenced_ids: tuple[str, ...] = ()
        self_parent_ids: tuple[str, ...] = ()
        cycle_ids: tuple[str, ...] = ()

        if sync_categories:
            page = 1
            while True:
                page_result = await self._client.fetch_categories_page(
                    page=page,
                    per_page=per_page,
                    language=config.language_code,
                )
                pages_fetched += 1
                if page_result.total is not None and expected_total is None:
                    expected_total = page_result.total
                if page_result.total_pages is not None and expected_total_pages is None:
                    expected_total_pages = page_result.total_pages

                if not page_result.items:
                    pagination_complete = (
                        expected_total_pages is None or pages_fetched >= expected_total_pages
                    )
                    break

                for raw_item in page_result.items:
                    categories_fetched += 1
                    normalized, reason = normalize_woocommerce_category(
                        raw_item,
                        expected_language=config.language_code,
                    )
                    if reason is not None or normalized is None:
                        skip_reasons[reason or "invalid_category"] += 1
                        continue
                    normalized_by_id[normalized.external_category_id] = normalized

                if expected_total_pages is not None and page >= expected_total_pages:
                    pagination_complete = True
                    break
                if len(page_result.items) < per_page and expected_total_pages is None:
                    pagination_complete = True
                    break
                if max_pages is not None and pages_fetched >= max_pages:
                    pagination_complete = False
                    break

                page += 1
                if config.request_delay_seconds > 0:
                    await asyncio.sleep(config.request_delay_seconds)

            if fence is not None:
                outcome = await self._repository.upsert_source_categories_hierarchy(
                    config.source_code,
                    tuple(normalized_by_id.values()),
                    dry_run=dry_run,
                    synced_at=now,
                    fence=fence,
                )
            else:
                outcome = await self._repository.upsert_source_categories_hierarchy(
                    config.source_code,
                    tuple(normalized_by_id.values()),
                    dry_run=dry_run,
                    synced_at=now,
                )
            created_count = outcome.created_count
            updated_count = outcome.updated_count
            unchanged_count = outcome.unchanged_count

            resolved_map = resolve_category_hierarchy(outcome.all_source_categories)
            root_count = sum(1 for r in resolved_map.values() if r.hierarchy_status == "root")
            resolved_count = sum(
                1 for r in resolved_map.values() if r.hierarchy_status == "resolved"
            )
            unresolved_parent_ids = tuple(
                sorted(
                    r.external_category_id
                    for r in resolved_map.values()
                    if r.hierarchy_status == "unresolved_parent"
                )
            )
            self_parent_ids = tuple(
                sorted(
                    r.external_category_id
                    for r in resolved_map.values()
                    if r.hierarchy_status == "self_parent"
                )
            )
            cycle_ids = tuple(
                sorted(
                    r.external_category_id
                    for r in resolved_map.values()
                    if r.hierarchy_status == "cycle_detected"
                )
            )
            acquired_ids = set(normalized_by_id.keys())
            missing_referenced_ids = tuple(
                sorted(
                    ext_id
                    for ext_id in outcome.referenced_external_category_ids
                    if ext_id not in acquired_ids
                )
            )

        final_tax_basis: PriceTaxBasis = "unspecified"
        final_provenance: str | None = None
        tax_basis_updated = False
        tax_basis_preserved_previous = False
        tax_basis_changed_from: PriceTaxBasis | None = None

        if sync_tax_basis:
            probe = await self._client.fetch_price_tax_basis()
            if probe.accessible and probe.price_tax_basis != "unspecified":
                requested_tax_basis = probe.price_tax_basis
                requested_provenance = probe.provenance
                verified_at: datetime | None = now
            elif explicit_price_tax_basis is not None and explicit_price_tax_basis != "unspecified":
                requested_tax_basis = explicit_price_tax_basis
                requested_provenance = (
                    explicit_price_tax_basis_provenance or "explicit_config:price_tax_basis"
                )
                verified_at = now
            else:
                requested_tax_basis = "unspecified"
                requested_provenance = probe.provenance
                verified_at = None

            if fence is not None or allow_verified_flip:
                tax_outcome = await self._repository.update_source_price_tax_basis(
                    config.source_code,
                    price_tax_basis=requested_tax_basis,
                    provenance=requested_provenance,
                    verified_at=verified_at,
                    dry_run=dry_run,
                    allow_verified_flip=allow_verified_flip,
                    fence=fence,
                )
            else:
                tax_outcome = await self._repository.update_source_price_tax_basis(
                    config.source_code,
                    price_tax_basis=requested_tax_basis,
                    provenance=requested_provenance,
                    verified_at=verified_at,
                    dry_run=dry_run,
                )
            final_tax_basis = tax_outcome.effective_basis
            final_provenance = tax_outcome.effective_provenance
            tax_basis_updated = tax_outcome.changed
            tax_basis_preserved_previous = tax_outcome.preserved_existing
            if (
                tax_outcome.changed
                and tax_outcome.previous_basis != "unspecified"
                and tax_outcome.effective_basis != tax_outcome.previous_basis
            ):
                tax_basis_changed_from = tax_outcome.previous_basis

        return WooCommerceMetadataSyncReport(
            source_code=config.source_code,
            dry_run=dry_run,
            sync_categories=sync_categories,
            sync_tax_basis=sync_tax_basis,
            language_code=config.language_code,
            pages_fetched=pages_fetched,
            expected_total=expected_total,
            expected_total_pages=expected_total_pages,
            pagination_complete=pagination_complete,
            categories_fetched=categories_fetched,
            categories_skipped=sum(skip_reasons.values()),
            categories_created=created_count,
            categories_updated=updated_count,
            categories_unchanged=unchanged_count,
            root_count=root_count,
            resolved_count=resolved_count,
            unresolved_parent_category_ids=unresolved_parent_ids,
            missing_referenced_category_ids=missing_referenced_ids,
            self_parent_category_ids=self_parent_ids,
            cycle_category_ids=cycle_ids,
            skip_reasons=dict(skip_reasons),
            price_tax_basis=final_tax_basis,
            price_tax_basis_provenance=final_provenance,
            tax_basis_updated=tax_basis_updated,
            tax_basis_preserved_previous=tax_basis_preserved_previous,
            tax_basis_changed_from=tax_basis_changed_from,
        )

    async def reconcile_catalogue_with_tax_basis(
        self,
        config: WooCommerceSourceConfig,
        *,
        product_sync_service: WooCommerceSyncService,
        fence: SyncExecutionFence | None = None,
    ) -> tuple[WooCommerceSyncResult, PriceTaxBasis]:
        """Verify tax basis before & after catalogue acquisition, BEFORE committing prices.

        Guarantees:
        1. Post-acquisition tax-setting validation executes BEFORE ``import_batch`` commits;
           if the upstream setting changed mid-scan or the post-scan probe fails, product
           prices are NOT committed and the source basis is marked
           ``uncertain_pending_reconciliation``.
        2. Before ``import_batch`` commits on a basis flip, the source basis transitions to
           ``uncertain_pending_reconciliation`` so price interpretation remains explicitly
           uncertain throughout any crash/interruption between product commit and final
           verified basis publication.
        3. Participates inside the caller's single catalogue execution lock (no nested lock).
        """
        pre_probe = await self._client.fetch_price_tax_basis()
        if not pre_probe.accessible or pre_probe.price_tax_basis not in (
            "tax_inclusive",
            "tax_exclusive",
        ):
            raise SyncValidationError(
                f"Cannot reconcile catalogue tax basis for '{config.source_code}': "
                f"pre-scan probe returned '{pre_probe.price_tax_basis}' ({pre_probe.provenance})."
            )

        post_probe_holder: list[PriceTaxBasis] = []
        post_prov_holder: list[str | None] = []

        async def _verify_post_acquisition_before_commit() -> None:
            try:
                post_probe = await self._client.fetch_price_tax_basis()
            except Exception as exc:
                await self._repository.update_source_price_tax_basis(
                    config.source_code,
                    price_tax_basis="uncertain_pending_reconciliation",
                    provenance=f"post_scan_tax_probe_failed:{type(exc).__name__}"[:255],
                    verified_at=None,
                    dry_run=False,
                    allow_verified_flip=True,
                    fence=fence,
                )
                raise SyncValidationError(
                    f"Post-scan tax-basis probe failed for '{config.source_code}'; "
                    "aborted catalogue commit and marked uncertain_pending_reconciliation."
                ) from exc

            if not post_probe.accessible or post_probe.price_tax_basis != pre_probe.price_tax_basis:
                await self._repository.update_source_price_tax_basis(
                    config.source_code,
                    price_tax_basis="uncertain_pending_reconciliation",
                    provenance=(
                        f"mid_scan_tax_basis_change: pre={pre_probe.price_tax_basis}, "
                        f"post={post_probe.price_tax_basis}"
                    )[:255],
                    verified_at=None,
                    dry_run=False,
                    allow_verified_flip=True,
                    fence=fence,
                )
                raise SyncValidationError(
                    f"Upstream tax basis changed mid-scan for '{config.source_code}': "
                    f"pre={pre_probe.price_tax_basis} vs post={post_probe.price_tax_basis}; "
                    "aborted catalogue commit and marked uncertain_pending_reconciliation."
                )

            # Pre-mark uncertain_pending_reconciliation if this is an actual basis flip,
            # so any interruption between import_batch and final basis publication stays
            # explicitly uncertain (no-op when basis is unchanged).
            await self._repository.update_source_price_tax_basis(
                config.source_code,
                price_tax_basis=post_probe.price_tax_basis,
                provenance=post_probe.provenance,
                verified_at=None,
                dry_run=False,
                allow_verified_flip=False,
                fence=fence,
            )
            post_probe_holder.append(post_probe.price_tax_basis)
            post_prov_holder.append(post_probe.provenance)

        sync_result = await product_sync_service.sync(
            config,
            mode="complete",
            dry_run=False,
            fence=fence,
            before_commit_check=_verify_post_acquisition_before_commit,
        )

        verified_basis = post_probe_holder[0] if post_probe_holder else pre_probe.price_tax_basis
        verified_prov = post_prov_holder[0] if post_prov_holder else pre_probe.provenance
        await self._repository.update_source_price_tax_basis(
            config.source_code,
            price_tax_basis=verified_basis,
            provenance=verified_prov,
            verified_at=datetime.now(UTC),
            dry_run=False,
            allow_verified_flip=True,
            fence=fence,
        )
        return sync_result, verified_basis
