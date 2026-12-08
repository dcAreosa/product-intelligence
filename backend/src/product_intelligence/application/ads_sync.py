"""Application orchestration for read-only Google Ads v26 reporting ingestion."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from product_intelligence.domain.ads import (
    ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
    ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
    AdsAccountConfig,
    AdsAccountDailyRow,
    AdsCampaignReportRow,
    AdsCatalogCandidate,
    AdsConversionActionMetadata,
    AdsCustomerMetadata,
    AdsImportSummary,
    AdsIngestionRepository,
    AdsProductReportRow,
    AdsReportType,
    AdsTransportError,
    AdsValidationError,
    GoogleAdsApiClient,
    NormalizedAdsCampaignFactInput,
    NormalizedAdsProductFactInput,
    build_ads_sku_index,
    compute_ads_campaign_content_hash,
    compute_ads_product_content_hash,
    micros_to_currency_decimal,
    normalize_ads_feed_label,
    normalize_ads_product_language,
    normalize_ads_sku,
    normalize_customer_id,
    resolve_ads_product_sku,
)
from product_intelligence.domain.sync import SyncExecutionFence


@dataclass(frozen=True, slots=True)
class AdsSyncResult:
    """Complete outcome of a single dry-run or committed Google Ads ingestion."""

    account_code: str
    customer_id: str
    date_start: date
    date_end: date
    report_type: AdsReportType
    dry_run: bool
    campaign_summary: AdsImportSummary | None
    product_summary: AdsImportSummary | None
    reconciliation: dict[str, object]
    identity_coverage: dict[str, object]
    conversion_governance: dict[str, object]
    warnings: tuple[str, ...]


def _serialize_campaign_totals(
    facts: Sequence[NormalizedAdsCampaignFactInput],
) -> dict[str, object]:
    impr = sum(f.impressions for f in facts)
    clicks = sum(f.clicks for f in facts)
    micros = sum(f.cost_micros for f in facts)
    conv = sum((f.conversions for f in facts), Decimal("0"))
    val = sum((f.conversions_value for f in facts), Decimal("0"))

    by_channel: dict[str, dict[str, object]] = {}
    grouped: dict[str, list[NormalizedAdsCampaignFactInput]] = defaultdict(list)
    for fact in facts:
        grouped[fact.advertising_channel_type].append(fact)
    for channel, items in sorted(grouped.items()):
        c_micros = sum(i.cost_micros for i in items)
        c_conv = sum((i.conversions for i in items), Decimal("0"))
        c_val = sum((i.conversions_value for i in items), Decimal("0"))
        by_channel[channel] = {
            "rows": len(items),
            "impressions": sum(i.impressions for i in items),
            "clicks": sum(i.clicks for i in items),
            "cost_micros": c_micros,
            "cost_eur": str(micros_to_currency_decimal(c_micros)),
            "conversions": str(c_conv.quantize(Decimal("0.000001"))),
            "conversions_value": str(c_val.quantize(Decimal("0.000001"))),
        }

    return {
        "rows": len(facts),
        "impressions": impr,
        "clicks": clicks,
        "cost_micros": micros,
        "cost_eur": str(micros_to_currency_decimal(micros)),
        "conversions": str(conv.quantize(Decimal("0.000001"))),
        "conversions_value": str(val.quantize(Decimal("0.000001"))),
        "by_channel_type": by_channel,
    }


def _serialize_account_totals(rows: Sequence[AdsAccountDailyRow]) -> dict[str, object]:
    impr = sum(r.impressions for r in rows)
    clicks = sum(r.clicks for r in rows)
    micros = sum(r.cost_micros for r in rows)
    conv = sum((r.conversions for r in rows), Decimal("0"))
    val = sum((r.conversions_value for r in rows), Decimal("0"))
    return {
        "rows": len(rows),
        "impressions": impr,
        "clicks": clicks,
        "cost_micros": micros,
        "cost_eur": str(micros_to_currency_decimal(micros)),
        "conversions": str(conv.quantize(Decimal("0.000001"))),
        "conversions_value": str(val.quantize(Decimal("0.000001"))),
    }


def _serialize_conversion_governance(
    actions: Sequence[AdsConversionActionMetadata],
) -> dict[str, object]:
    primary_enabled = [
        {
            "id": a.conversion_action_id,
            "name": a.name,
            "category": a.category,
            "type": a.action_type,
            "counting_type": a.counting_type,
            "attribution_model": a.attribution_model,
            "default_currency_code": a.default_currency_code,
        }
        for a in actions
        if a.status == "ENABLED" and a.include_in_conversions_metric
    ]
    excluded_enabled = [
        {
            "id": a.conversion_action_id,
            "name": a.name,
            "category": a.category,
            "type": a.action_type,
        }
        for a in actions
        if a.status == "ENABLED" and not a.include_in_conversions_metric
    ]
    return {
        "total_conversion_actions": len(actions),
        "active_primary_actions": primary_enabled,
        "active_secondary_excluded_count": len(excluded_enabled),
        "uses_all_conversions_metric": False,
        "note": (
            "Metrics ingest primary metrics.conversions / metrics.conversions_value only; "
            "all_conversions is excluded because secondary actions (e.g. view_item) inflate counts."
        ),
    }


@dataclass(slots=True)
class _WeightBucket:
    clicks: int = 0
    cost_micros: int = 0
    conversions_value: Decimal = Decimal("0")


def _compute_identity_coverage(
    product_facts: Sequence[NormalizedAdsProductFactInput],
    sku_index: dict[str, list[AdsCatalogCandidate]],
) -> dict[str, object]:
    distinct_items: dict[str, str] = {}
    matched_ids: set[str] = set()
    ambiguous_ids: set[str] = set()
    unmatched_ids: set[str] = set()
    blank_rows = 0

    totals = _WeightBucket()
    matched_w = _WeightBucket()
    ambiguous_w = _WeightBucket()
    unmatched_w = _WeightBucket()
    blank_w = _WeightBucket()

    market_buckets: dict[tuple[str, str], dict[str, object]] = {}

    for fact in product_facts:
        resolution = resolve_ads_product_sku(fact.raw_product_item_id, sku_index)
        totals.clicks += fact.clicks
        totals.cost_micros += fact.cost_micros
        totals.conversions_value += fact.conversions_value

        if fact.normalized_sku is not None:
            distinct_items[fact.normalized_sku] = resolution.match_status

        if resolution.match_status == "blank":
            blank_rows += 1
            target_w = blank_w
        elif resolution.match_status == "matched":
            assert fact.normalized_sku is not None
            matched_ids.add(fact.normalized_sku)
            target_w = matched_w
        elif resolution.match_status == "ambiguous":
            assert fact.normalized_sku is not None
            ambiguous_ids.add(fact.normalized_sku)
            target_w = ambiguous_w
        else:
            assert fact.normalized_sku is not None
            unmatched_ids.add(fact.normalized_sku)
            target_w = unmatched_w

        target_w.clicks += fact.clicks
        target_w.cost_micros += fact.cost_micros
        target_w.conversions_value += fact.conversions_value

        m_key = (fact.product_language, fact.product_feed_label)
        mb = market_buckets.setdefault(
            m_key,
            {
                "product_language": fact.product_language,
                "product_feed_label": fact.product_feed_label,
                "rows": 0,
                "clicks": 0,
                "matched_clicks": 0,
                "cost_micros": 0,
                "matched_cost_micros": 0,
                "conversions_value": Decimal("0"),
                "matched_conversions_value": Decimal("0"),
            },
        )
        mb["rows"] = int(mb["rows"]) + 1  # type: ignore[arg-type]
        mb["clicks"] = int(mb["clicks"]) + fact.clicks  # type: ignore[arg-type]
        mb["cost_micros"] = int(mb["cost_micros"]) + fact.cost_micros  # type: ignore[arg-type]
        mb["conversions_value"] = Decimal(str(mb["conversions_value"])) + fact.conversions_value
        if resolution.match_status == "matched":
            mb["matched_clicks"] = int(mb["matched_clicks"]) + fact.clicks  # type: ignore[arg-type]
            mb["matched_cost_micros"] = (
                int(mb["matched_cost_micros"]) + fact.cost_micros  # type: ignore[arg-type]
            )
            mb["matched_conversions_value"] = (
                Decimal(str(mb["matched_conversions_value"])) + fact.conversions_value
            )

    def _share(num: int | Decimal, den: int | Decimal) -> float | None:
        if Decimal(den) <= Decimal("0"):
            return None
        return float((Decimal(num) / Decimal(den)).quantize(Decimal("0.0001")))

    market_list: list[dict[str, object]] = []
    for (_, _), mb in sorted(market_buckets.items()):
        c_tot = int(mb["cost_micros"])  # type: ignore[arg-type]
        c_match = int(mb["matched_cost_micros"])  # type: ignore[arg-type]
        clk_tot = int(mb["clicks"])  # type: ignore[arg-type]
        clk_match = int(mb["matched_clicks"])  # type: ignore[arg-type]
        val_tot = Decimal(str(mb["conversions_value"]))
        val_match = Decimal(str(mb["matched_conversions_value"]))
        market_list.append(
            {
                "product_language": mb["product_language"],
                "product_feed_label": mb["product_feed_label"],
                "rows": mb["rows"],
                "clicks": clk_tot,
                "matched_clicks": clk_match,
                "matched_click_share": _share(clk_match, clk_tot),
                "cost_eur": str(micros_to_currency_decimal(c_tot)),
                "matched_cost_eur": str(micros_to_currency_decimal(c_match)),
                "matched_cost_share": _share(c_match, c_tot),
                "conversions_value": str(val_tot.quantize(Decimal("0.000001"))),
                "matched_conversions_value": str(val_match.quantize(Decimal("0.000001"))),
                "matched_conversions_value_share": _share(val_match, val_tot),
            }
        )

    return {
        "distinct_product_item_ids": len(distinct_items),
        "exact_matched_ids": len(matched_ids),
        "ambiguous_ids": len(ambiguous_ids),
        "ambiguous_skus": sorted(ambiguous_ids),
        "unmatched_ids": len(unmatched_ids),
        "blank_identifier_rows": blank_rows,
        "matched_clicks": matched_w.clicks,
        "total_clicks": totals.clicks,
        "matched_click_share": _share(matched_w.clicks, totals.clicks),
        "matched_cost_micros": matched_w.cost_micros,
        "total_cost_micros": totals.cost_micros,
        "matched_cost_eur": str(micros_to_currency_decimal(matched_w.cost_micros)),
        "total_cost_eur": str(micros_to_currency_decimal(totals.cost_micros)),
        "matched_cost_share": _share(matched_w.cost_micros, totals.cost_micros),
        "matched_conversions_value": str(matched_w.conversions_value.quantize(Decimal("0.000001"))),
        "total_conversions_value": str(totals.conversions_value.quantize(Decimal("0.000001"))),
        "matched_conversions_value_share": _share(
            matched_w.conversions_value, totals.conversions_value
        ),
        "ambiguous_cost_eur": str(micros_to_currency_decimal(ambiguous_w.cost_micros)),
        "unmatched_cost_eur": str(micros_to_currency_decimal(unmatched_w.cost_micros)),
        "blank_cost_eur": str(micros_to_currency_decimal(blank_w.cost_micros)),
        "by_language_market": market_list,
    }


class AdsSyncService:
    """Fetch, verify, reconcile, and transactionally persist Google Ads reports."""

    def __init__(
        self,
        *,
        client: GoogleAdsApiClient,
        ingestion_repository: AdsIngestionRepository,
    ) -> None:
        self._client = client
        self._repository = ingestion_repository

    async def sync_reports(
        self,
        config: AdsAccountConfig,
        *,
        date_start: date,
        date_end: date,
        report_type: AdsReportType = "all",
        dry_run: bool = False,
        skip_customer_check: bool = False,
        fence: SyncExecutionFence | None = None,
    ) -> AdsSyncResult:
        """Fetch bounded Google Ads reports and import atomically (or preview on dry-run)."""
        if date_start > date_end:
            raise AdsValidationError(f"date_start ({date_start}) must be <= date_end ({date_end}).")
        if not config.account_code.strip():
            raise AdsValidationError("account_code must not be empty.")
        normalized_cid = normalize_customer_id(config.customer_id)
        currency_code = config.currency_code.strip().upper()
        if len(currency_code) != 3:
            raise AdsValidationError(f"Invalid currency_code: {config.currency_code!r}.")

        norm_config = AdsAccountConfig(
            account_code=config.account_code.strip(),
            customer_id=normalized_cid,
            display_name=config.display_name.strip(),
            currency_code=currency_code,
            time_zone=config.time_zone.strip(),
            eligible_source_codes=tuple(config.eligible_source_codes),
            merchant_ids=tuple(config.merchant_ids),
            item_id_strategy=config.item_id_strategy,
            source_kind=config.source_kind,
            lifecycle_status=config.lifecycle_status,
            is_preferred=config.is_preferred,
            config_version=config.config_version,
            login_customer_id=config.login_customer_id,
        )

        if not dry_run:
            await self._repository.upsert_account(norm_config)

        async def _record_failure(
            *,
            failed_type: AdsReportType,
            report_def: str,
            reason: str,
            total_records: int = 0,
            meta: dict[str, object] | None = None,
        ) -> None:
            if dry_run:
                return
            existing = await self._repository.get_account(norm_config.account_code)
            if existing is None:
                return
            await self._repository.record_failed_import(
                account_code=norm_config.account_code,
                report_type=failed_type,
                report_definition=report_def,
                currency_code=currency_code,
                date_start=date_start,
                date_end=date_end,
                total_records=total_records,
                quality_metadata=meta or {},
                error_summary=reason,
            )

        customer_meta: AdsCustomerMetadata | None = None
        try:
            if not skip_customer_check:
                customer_meta = await self._client.fetch_customer_metadata(
                    customer_id=normalized_cid,
                    login_customer_id=norm_config.login_customer_id,
                )
                if customer_meta.currency_code and customer_meta.currency_code != currency_code:
                    raise AdsValidationError(
                        f"Google Ads customer {normalized_cid} currency "
                        f"'{customer_meta.currency_code}' != configured '{currency_code}'."
                    )

            conv_actions = await self._client.fetch_conversion_actions(
                customer_id=normalized_cid,
                login_customer_id=norm_config.login_customer_id,
            )
            account_daily = await self._client.fetch_account_daily_totals(
                customer_id=normalized_cid,
                date_start=date_start,
                date_end=date_end,
                login_customer_id=norm_config.login_customer_id,
            )
            if not account_daily.pagination_complete:
                raise AdsValidationError("Account totals pagination was incomplete.")

            campaign_result = None
            product_result = None
            if report_type in ("campaign", "all"):
                campaign_result = await self._client.fetch_campaign_daily_report(
                    customer_id=normalized_cid,
                    date_start=date_start,
                    date_end=date_end,
                    login_customer_id=norm_config.login_customer_id,
                )
                if not campaign_result.pagination_complete:
                    raise AdsValidationError("Campaign report pagination was incomplete.")
            if report_type in ("product", "all"):
                product_result = await self._client.fetch_shopping_product_daily_report(
                    customer_id=normalized_cid,
                    date_start=date_start,
                    date_end=date_end,
                    login_customer_id=norm_config.login_customer_id,
                )
                if not product_result.pagination_complete:
                    raise AdsValidationError("Shopping product report pagination was incomplete.")
        except (AdsTransportError, AdsValidationError) as exc:
            await _record_failure(
                failed_type=report_type,
                report_def=(
                    ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION
                    if report_type == "campaign"
                    else ACTIVE_ADS_PRODUCT_REPORT_DEFINITION
                ),
                reason=str(exc),
                meta={"customer_id": normalized_cid, "stage": "fetch"},
            )
            raise

        campaign_facts = (
            self._normalize_campaign_rows(
                campaign_result.rows,
                currency_code=currency_code,
                date_start=date_start,
                date_end=date_end,
            )
            if campaign_result is not None
            else ()
        )
        product_facts = (
            self._normalize_product_rows(
                product_result.rows,
                currency_code=currency_code,
                date_start=date_start,
                date_end=date_end,
                allowed_merchant_ids=norm_config.merchant_ids,
            )
            if product_result is not None
            else ()
        )

        # Compute conversion governance, reconciliation, and identity coverage
        conv_gov = _serialize_conversion_governance(conv_actions)
        acct_totals = _serialize_account_totals(account_daily.rows)
        camp_totals = _serialize_campaign_totals(campaign_facts) if campaign_result else None

        prod_micros = sum(f.cost_micros for f in product_facts)
        prod_clicks = sum(f.clicks for f in product_facts)
        prod_impr = sum(f.impressions for f in product_facts)
        prod_conv = sum((f.conversions for f in product_facts), Decimal("0"))
        prod_val = sum((f.conversions_value for f in product_facts), Decimal("0"))

        warnings: list[str] = []
        reconciliation: dict[str, object] = {
            "account_totals": acct_totals,
            "campaign_totals": camp_totals,
            "product_totals": (
                {
                    "rows": len(product_facts),
                    "impressions": prod_impr,
                    "clicks": prod_clicks,
                    "cost_micros": prod_micros,
                    "cost_eur": str(micros_to_currency_decimal(prod_micros)),
                    "conversions": str(prod_conv.quantize(Decimal("0.000001"))),
                    "conversions_value": str(prod_val.quantize(Decimal("0.000001"))),
                }
                if product_result is not None
                else None
            ),
        }

        if campaign_result is not None:
            acct_cost = sum(r.cost_micros for r in account_daily.rows)
            camp_cost = sum(f.cost_micros for f in campaign_facts)
            acct_conv = sum((r.conversions for r in account_daily.rows), Decimal("0"))
            camp_conv = sum((f.conversions for f in campaign_facts), Decimal("0"))
            conv_delta = (camp_conv - acct_conv).quantize(Decimal("0.000001"))
            reconciliation["campaign_vs_account_cost_delta_micros"] = camp_cost - acct_cost
            reconciliation["campaign_vs_account_conversions_delta"] = str(conv_delta)
            if camp_cost != acct_cost:
                warnings.append(
                    f"Campaign cost delta vs account totals: {camp_cost - acct_cost} micros."
                )
            if conv_delta != Decimal("0.000000"):
                warnings.append(
                    f"Campaign vs account DDA conversions delta ({conv_delta}) due to rounding."
                )

        if product_facts:
            candidates = await self._repository.list_eligible_catalog_candidates(
                norm_config.eligible_source_codes
            )
            sku_index = build_ads_sku_index(candidates, norm_config.eligible_source_codes)
            identity_coverage = _compute_identity_coverage(product_facts, sku_index)
            unmatched_share = identity_coverage.get("matched_cost_share")
            if isinstance(unmatched_share, float) and unmatched_share < 1.0:
                warnings.append(
                    f"Catalog identity coverage is {unmatched_share * 100:.2f}% of product spend "
                    f"(unmatched SKUs={identity_coverage['unmatched_ids']}, "
                    f"ambiguous={identity_coverage['ambiguous_ids']}, "
                    f"blank_rows={identity_coverage['blank_identifier_rows']})."
                )
        else:
            identity_coverage = {}

        if product_result is not None:
            warnings.append(
                "Product-level shopping_performance_view impressions reflect multi-item carousel "
                "occurrences and must not be summed into account impressions."
            )

        campaign_summary: AdsImportSummary | None = None
        product_summary: AdsImportSummary | None = None

        common_meta: dict[str, object] = {
            "customer_id": normalized_cid,
            "customer_descriptive_name": (
                customer_meta.descriptive_name if customer_meta else norm_config.display_name
            ),
            "conversion_governance": conv_gov,
            "reconciliation": reconciliation,
            "warnings": warnings,
        }

        if not dry_run and campaign_result is not None and product_result is not None:
            camp_meta = {
                **common_meta,
                "pages_fetched": campaign_result.pages_fetched,
                "pagination_complete": campaign_result.pagination_complete,
            }
            prod_meta = {
                **common_meta,
                "pages_fetched": product_result.pages_fetched,
                "pagination_complete": product_result.pagination_complete,
                "identity_coverage": identity_coverage,
            }
            try:
                if fence is not None:
                    (
                        campaign_summary,
                        product_summary,
                    ) = await self._repository.import_combined_snapshot(
                        account_code=norm_config.account_code,
                        campaign_report_definition=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
                        product_report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                        currency_code=currency_code,
                        date_start=date_start,
                        date_end=date_end,
                        campaign_quality_metadata=camp_meta,
                        product_quality_metadata=prod_meta,
                        campaign_facts=campaign_facts,
                        product_facts=product_facts,
                        fence=fence,
                    )
                else:
                    (
                        campaign_summary,
                        product_summary,
                    ) = await self._repository.import_combined_snapshot(
                        account_code=norm_config.account_code,
                        campaign_report_definition=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
                        product_report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                        currency_code=currency_code,
                        date_start=date_start,
                        date_end=date_end,
                        campaign_quality_metadata=camp_meta,
                        product_quality_metadata=prod_meta,
                        campaign_facts=campaign_facts,
                        product_facts=product_facts,
                    )
            except Exception as exc:
                await _record_failure(
                    failed_type="all",
                    report_def=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
                    reason=str(exc),
                    total_records=len(campaign_facts) + len(product_facts),
                    meta={**common_meta, "atomic_combined_rollback": True},
                )
                raise
        else:
            if campaign_result is not None:
                camp_meta = {
                    **common_meta,
                    "pages_fetched": campaign_result.pages_fetched,
                    "pagination_complete": campaign_result.pagination_complete,
                }
                if dry_run:
                    campaign_summary = await self._repository.preview_campaign_snapshot(
                        account_code=norm_config.account_code,
                        report_definition=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
                        date_start=date_start,
                        date_end=date_end,
                        facts=campaign_facts,
                    )
                else:
                    try:
                        if fence is not None:
                            campaign_summary = await self._repository.import_campaign_snapshot(
                                account_code=norm_config.account_code,
                                report_definition=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
                                currency_code=currency_code,
                                date_start=date_start,
                                date_end=date_end,
                                quality_metadata=camp_meta,
                                facts=campaign_facts,
                                fence=fence,
                            )
                        else:
                            campaign_summary = await self._repository.import_campaign_snapshot(
                                account_code=norm_config.account_code,
                                report_definition=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
                                currency_code=currency_code,
                                date_start=date_start,
                                date_end=date_end,
                                quality_metadata=camp_meta,
                                facts=campaign_facts,
                            )
                    except Exception as exc:
                        await _record_failure(
                            failed_type="campaign",
                            report_def=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
                            reason=str(exc),
                            total_records=len(campaign_facts),
                            meta=camp_meta,
                        )
                        raise

            if product_result is not None:
                prod_meta = {
                    **common_meta,
                    "pages_fetched": product_result.pages_fetched,
                    "pagination_complete": product_result.pagination_complete,
                    "identity_coverage": identity_coverage,
                }
                if dry_run:
                    product_summary = await self._repository.preview_product_snapshot(
                        account_code=norm_config.account_code,
                        report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                        date_start=date_start,
                        date_end=date_end,
                        facts=product_facts,
                    )
                else:
                    try:
                        if fence is not None:
                            product_summary = await self._repository.import_product_snapshot(
                                account_code=norm_config.account_code,
                                report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                                currency_code=currency_code,
                                date_start=date_start,
                                date_end=date_end,
                                quality_metadata=prod_meta,
                                facts=product_facts,
                                fence=fence,
                            )
                        else:
                            product_summary = await self._repository.import_product_snapshot(
                                account_code=norm_config.account_code,
                                report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                                currency_code=currency_code,
                                date_start=date_start,
                                date_end=date_end,
                                quality_metadata=prod_meta,
                                facts=product_facts,
                            )
                    except Exception as exc:
                        await _record_failure(
                            failed_type="product",
                            report_def=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                            reason=str(exc),
                            total_records=len(product_facts),
                            meta=prod_meta,
                        )
                        raise

        return AdsSyncResult(
            account_code=norm_config.account_code,
            customer_id=normalized_cid,
            date_start=date_start,
            date_end=date_end,
            report_type=report_type,
            dry_run=dry_run,
            campaign_summary=campaign_summary,
            product_summary=product_summary,
            reconciliation=reconciliation,
            identity_coverage=identity_coverage,
            conversion_governance=conv_gov,
            warnings=tuple(warnings),
        )

    def _normalize_campaign_rows(
        self,
        rows: Sequence[AdsCampaignReportRow],
        *,
        currency_code: str,
        date_start: date,
        date_end: date,
    ) -> tuple[NormalizedAdsCampaignFactInput, ...]:
        facts: list[NormalizedAdsCampaignFactInput] = []
        for row in rows:
            if row.report_date < date_start or row.report_date > date_end:
                raise AdsValidationError(
                    f"Campaign row date {row.report_date} outside window {date_start}..{date_end}."
                )
            if not row.campaign_id.strip():
                raise AdsValidationError("Campaign row is missing campaign.id.")
            campaign_id = row.campaign_id.strip()
            campaign_name = row.campaign_name.strip() or f"Campaign {campaign_id}"
            campaign_status = row.campaign_status.strip() or "UNKNOWN"
            channel = row.advertising_channel_type.strip() or "UNKNOWN"
            facts.append(
                NormalizedAdsCampaignFactInput(
                    report_date=row.report_date,
                    campaign_id=campaign_id,
                    campaign_name=campaign_name,
                    campaign_status=campaign_status,
                    advertising_channel_type=channel,
                    currency_code=currency_code,
                    impressions=row.impressions,
                    clicks=row.clicks,
                    cost_micros=row.cost_micros,
                    conversions=row.conversions,
                    conversions_value=row.conversions_value,
                    content_hash=compute_ads_campaign_content_hash(
                        report_date=row.report_date,
                        campaign_id=campaign_id,
                        campaign_name=campaign_name,
                        campaign_status=campaign_status,
                        advertising_channel_type=channel,
                        currency_code=currency_code,
                        impressions=row.impressions,
                        clicks=row.clicks,
                        cost_micros=row.cost_micros,
                        conversions=row.conversions,
                        conversions_value=row.conversions_value,
                    ),
                )
            )
        return tuple(facts)

    def _normalize_product_rows(
        self,
        rows: Sequence[AdsProductReportRow],
        *,
        currency_code: str,
        date_start: date,
        date_end: date,
        allowed_merchant_ids: Sequence[str],
    ) -> tuple[NormalizedAdsProductFactInput, ...]:
        allowed_merchants = {m.strip() for m in allowed_merchant_ids if m.strip()}
        facts: list[NormalizedAdsProductFactInput] = []
        for row in rows:
            if row.report_date < date_start or row.report_date > date_end:
                raise AdsValidationError(
                    f"Product row date {row.report_date} outside window {date_start}..{date_end}."
                )
            if not row.campaign_id.strip():
                raise AdsValidationError("Shopping product row is missing campaign.id.")
            merchant_id = row.merchant_id.strip()
            if allowed_merchants and merchant_id and merchant_id not in allowed_merchants:
                raise AdsValidationError(
                    f"Unexpected Merchant Center ID {merchant_id!r}; "
                    f"expected {sorted(allowed_merchants)}."
                )

            campaign_id = row.campaign_id.strip()
            campaign_name = row.campaign_name.strip() or f"Campaign {campaign_id}"
            channel = row.advertising_channel_type.strip() or "UNKNOWN"
            raw_item_clean = (
                row.raw_product_item_id.strip() if row.raw_product_item_id is not None else ""
            )
            product_item_id = raw_item_clean  # "" preserves blank identifiers safely
            raw_item_store = raw_item_clean if raw_item_clean else None
            norm_sku = normalize_ads_sku(raw_item_clean)

            raw_lang, norm_lang = normalize_ads_product_language(row.raw_product_language)
            raw_lbl, norm_lbl = normalize_ads_feed_label(row.raw_feed_label)

            facts.append(
                NormalizedAdsProductFactInput(
                    report_date=row.report_date,
                    campaign_id=campaign_id,
                    campaign_name=campaign_name,
                    advertising_channel_type=channel,
                    merchant_id=merchant_id,
                    product_item_id=product_item_id,
                    raw_product_item_id=raw_item_store,
                    normalized_sku=norm_sku,
                    product_language=norm_lang,
                    raw_product_language=raw_lang,
                    product_feed_label=norm_lbl,
                    raw_feed_label=raw_lbl,
                    currency_code=currency_code,
                    impressions=row.impressions,
                    clicks=row.clicks,
                    cost_micros=row.cost_micros,
                    conversions=row.conversions,
                    conversions_value=row.conversions_value,
                    content_hash=compute_ads_product_content_hash(
                        report_date=row.report_date,
                        campaign_id=campaign_id,
                        campaign_name=campaign_name,
                        advertising_channel_type=channel,
                        merchant_id=merchant_id,
                        product_item_id=product_item_id,
                        product_language=norm_lang,
                        product_feed_label=norm_lbl,
                        currency_code=currency_code,
                        impressions=row.impressions,
                        clicks=row.clicks,
                        cost_micros=row.cost_micros,
                        conversions=row.conversions,
                        conversions_value=row.conversions_value,
                    ),
                )
            )
        return tuple(facts)
