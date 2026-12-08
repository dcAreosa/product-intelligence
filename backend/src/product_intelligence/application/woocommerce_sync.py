import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import datetime
from time import monotonic
from urllib.parse import urlparse

from product_intelligence.domain.products import (
    NormalizedProductInput,
    ProductIngestionRepository,
    SourceDescriptor,
    normalize_media_host,
)
from product_intelligence.domain.sync import SyncExecutionFence
from product_intelligence.domain.woocommerce import (
    SyncMode,
    WooCommerceRestClient,
    WooCommerceSourceConfig,
    WooCommerceSyncResult,
    WooCommerceTransportError,
    normalize_woocommerce_simple_product,
)


class WooCommerceSyncService:
    """Orchestrates bounded sample and complete Spanish simple-product imports."""

    def __init__(
        self,
        repository: ProductIngestionRepository,
        client: WooCommerceRestClient,
    ) -> None:
        self._repository = repository
        self._client = client

    async def sync(
        self,
        config: WooCommerceSourceConfig,
        *,
        mode: SyncMode = "sample",
        sample_limit: int = 25,
        modified_after: datetime | None = None,
        modified_before: datetime | None = None,
        dry_run: bool = False,
        fence: SyncExecutionFence | None = None,
        before_commit_check: Callable[[], Awaitable[None]] | None = None,
    ) -> WooCommerceSyncResult:
        """Fetch, validate, normalize, and persist (or dry-run diff) WooCommerce products."""
        if mode == "sample" and sample_limit < 1:
            raise ValueError("sample_limit must be >= 1 in sample mode")
        if (
            modified_after is not None
            and modified_before is not None
            and modified_after >= modified_before
        ):
            raise ValueError("modified_after must be strictly earlier than modified_before")

        started = monotonic()
        canonical_hosts = tuple(
            dict.fromkeys(h.strip().lower() for h in config.canonical_hosts if h.strip())
        )
        local_host_list = [h.strip().lower() for h in config.local_hosts if h.strip()]
        parsed_host = (urlparse(config.base_url).hostname or "").strip().lower()
        if (
            parsed_host
            and parsed_host not in canonical_hosts
            and parsed_host not in local_host_list
        ):
            local_host_list.append(parsed_host)
        normalized_local_hosts = tuple(dict.fromkeys(local_host_list))
        media_delivery_host = normalize_media_host(config.media_delivery_host)
        source = SourceDescriptor(
            code=config.source_code,
            name=config.source_name,
            source_type="woocommerce_rest",
            canonical_hosts=canonical_hosts,
            local_hosts=normalized_local_hosts,
            media_delivery_host=media_delivery_host,
        )
        run_label = f"woocommerce:{mode}:{config.language_code}"

        accepted_by_ext_id: dict[str, NormalizedProductInput] = {}
        duplicate_external_ids: set[str] = set()
        skip_reasons: Counter[str] = Counter()
        reject_reasons: Counter[str] = Counter()
        unexpected_fallback_languages: Counter[str] = Counter()
        fetched_count = 0
        pages_fetched = 0
        expected_total: int | None = None
        expected_total_pages: int | None = None
        pagination_header_mismatches = 0
        pagination_complete = False

        try:
            page = 1
            while True:
                if modified_before is not None:
                    page_result = await self._client.fetch_products_page(
                        page=page,
                        per_page=config.per_page,
                        product_type="simple",
                        language=config.language_code,
                        modified_after=modified_after,
                        modified_before=modified_before,
                    )
                else:
                    page_result = await self._client.fetch_products_page(
                        page=page,
                        per_page=config.per_page,
                        product_type="simple",
                        language=config.language_code,
                        modified_after=modified_after,
                    )
                pages_fetched += 1
                if page_result.total is not None:
                    if expected_total is None:
                        expected_total = page_result.total
                    elif page_result.total != expected_total:
                        pagination_header_mismatches += 1
                if page_result.total_pages is not None:
                    if expected_total_pages is None:
                        expected_total_pages = page_result.total_pages
                    elif page_result.total_pages != expected_total_pages:
                        pagination_header_mismatches += 1

                if not page_result.items:
                    pagination_complete = (
                        expected_total_pages is None
                        or expected_total_pages == 0
                        or pages_fetched >= expected_total_pages
                    )
                    break

                for raw_item in page_result.items:
                    fetched_count += 1
                    normalized, skip_reason, reject_reason = normalize_woocommerce_simple_product(
                        raw_item,
                        currency=config.currency,
                        expected_language=config.language_code,
                        local_hosts=normalized_local_hosts,
                        media_delivery_host=media_delivery_host,
                    )
                    if skip_reason is not None:
                        skip_reasons[skip_reason] += 1
                        if skip_reason.startswith("non_target_language:"):
                            lang_tag = skip_reason.split(":", 1)[1]
                            unexpected_fallback_languages[lang_tag] += 1
                        continue
                    if reject_reason is not None or normalized is None:
                        reject_reasons[reject_reason or "unknown_rejection"] += 1
                        continue

                    if normalized.external_id in accepted_by_ext_id:
                        duplicate_external_ids.add(normalized.external_id)
                    accepted_by_ext_id[normalized.external_id] = normalized
                    if mode == "sample" and len(accepted_by_ext_id) >= sample_limit:
                        break

                if mode == "sample" and len(accepted_by_ext_id) >= sample_limit:
                    pagination_complete = False
                    break

                if expected_total_pages is not None and page >= expected_total_pages:
                    pagination_complete = True
                    break

                if expected_total_pages is None and len(page_result.items) < config.per_page:
                    pagination_complete = True
                    break

                page += 1
                if config.request_delay_seconds > 0:
                    await asyncio.sleep(config.request_delay_seconds)

            if mode in ("complete", "modified_since"):
                if pagination_header_mismatches > 0:
                    raise WooCommerceTransportError(
                        f"Inconsistent pagination headers mid-scan for {config.source_code}; "
                        "refusing partial or mutated snapshot."
                    )
                if (
                    expected_total_pages is not None
                    and expected_total_pages > 0
                    and pages_fetched < expected_total_pages
                ):
                    raise WooCommerceTransportError(
                        f"Incomplete pagination for {config.source_code}: "
                        f"fetched {pages_fetched}/{expected_total_pages} pages"
                    )
                if expected_total is not None and fetched_count < expected_total:
                    raise WooCommerceTransportError(
                        f"Incomplete product count for {config.source_code}: "
                        f"fetched {fetched_count}/{expected_total} items"
                    )
                pagination_complete = True
        except WooCommerceTransportError as exc:
            if not dry_run:
                await self._repository.record_failed_run(
                    source=source,
                    fixture_name=run_label,
                    total_records=fetched_count,
                    error_summary=str(exc),
                )
            raise

        accepted_products = list(accepted_by_ext_id.values())
        sku_counts = Counter(p.sku for p in accepted_products if p.sku is not None)
        duplicate_skus = sorted(sku for sku, count in sku_counts.items() if count > 1)
        missing_sku_count = sum(1 for p in accepted_products if p.sku is None)
        skipped_count = sum(skip_reasons.values())
        rejected_count = sum(reject_reasons.values())

        complete_scope: tuple[str, str] | None = (
            ("simple", config.language_code.lower())
            if mode == "complete" and modified_after is None and pagination_complete
            else None
        )

        if dry_run:
            diff = await self._repository.preview_import_diff(
                config.source_code,
                accepted_products,
                complete_scope=complete_scope,
            )
            return WooCommerceSyncResult(
                source_code=config.source_code,
                mode=mode,
                run_id=0,
                status="dry_run",
                fetched_count=fetched_count,
                imported_count=diff.incoming_total,
                created_count=len(diff.created_external_ids),
                updated_count=len(diff.changed_external_ids),
                unchanged_count=len(diff.unchanged_external_ids),
                skipped_count=skipped_count,
                rejected_count=rejected_count,
                deactivated_count=0,
                skip_reasons=dict(skip_reasons),
                reject_reasons=dict(reject_reasons),
                duplicate_skus=duplicate_skus,
                missing_sku_count=missing_sku_count,
                pages_fetched=pages_fetched,
                expected_total=expected_total,
                expected_total_pages=expected_total_pages,
                pagination_complete=pagination_complete,
                duration_seconds=round(monotonic() - started, 3),
                dry_run=True,
                duplicate_external_ids=sorted(duplicate_external_ids),
                unexpected_fallback_languages=dict(unexpected_fallback_languages),
                deactivated_candidate_external_ids=list(diff.deactivated_candidate_external_ids),
                pagination_header_mismatches=pagination_header_mismatches,
            )

        if before_commit_check is not None:
            await before_commit_check()

        if fence is not None:
            summary = await self._repository.import_batch(
                source,
                run_label,
                accepted_products,
                records_skipped=skipped_count,
                complete_scope=complete_scope,
                fence=fence,
            )
        else:
            summary = await self._repository.import_batch(
                source,
                run_label,
                accepted_products,
                records_skipped=skipped_count,
                complete_scope=complete_scope,
            )

        return WooCommerceSyncResult(
            source_code=config.source_code,
            mode=mode,
            run_id=summary.run_id,
            status=summary.status,
            fetched_count=fetched_count,
            imported_count=summary.records_total,
            created_count=summary.records_created,
            updated_count=summary.records_updated,
            unchanged_count=summary.records_unchanged,
            skipped_count=skipped_count,
            rejected_count=rejected_count,
            deactivated_count=summary.records_deactivated,
            skip_reasons=dict(skip_reasons),
            reject_reasons=dict(reject_reasons),
            duplicate_skus=duplicate_skus,
            missing_sku_count=missing_sku_count,
            pages_fetched=pages_fetched,
            expected_total=expected_total,
            expected_total_pages=expected_total_pages,
            pagination_complete=pagination_complete,
            duration_seconds=round(monotonic() - started, 3),
            dry_run=False,
            duplicate_external_ids=sorted(duplicate_external_ids),
            unexpected_fallback_languages=dict(unexpected_fallback_languages),
            deactivated_candidate_external_ids=[],
            pagination_header_mismatches=pagination_header_mismatches,
        )
