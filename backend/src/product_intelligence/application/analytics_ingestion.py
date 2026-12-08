import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal, cast

from pydantic import BaseModel, Field, ValidationError, field_validator

from product_intelligence.domain.analytics import (
    AnalyticsIngestionRepository,
    AnalyticsNotFoundError,
    AnalyticsPropertyConfig,
    AnalyticsValidationError,
    Ga4ImportSummary,
    ItemIdStrategy,
    NormalizedGa4FactInput,
    PropertyLifecycleStatus,
    PropertySourceKind,
    compute_ga4_fact_content_hash,
    normalize_ga4_item_variant,
)
from product_intelligence.domain.sync import SyncExecutionFence


class _PropertyConfigSchema(BaseModel):
    property_code: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=128)
    time_zone: str = Field(min_length=1, max_length=64)
    currency_code: str = Field(min_length=3, max_length=3)
    eligible_source_codes: list[str] = Field(min_length=1)
    item_id_strategy: ItemIdStrategy
    source_kind: PropertySourceKind = "synthetic"
    ga4_property_id: str | None = Field(default=None, max_length=64)
    lifecycle_status: PropertyLifecycleStatus = "active"
    is_preferred: bool = False
    config_version: int = Field(default=1, ge=1)

    @field_validator("property_code", "display_name", "time_zone")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be empty")
        return cleaned

    @field_validator("currency_code")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if len(cleaned) != 3 or not cleaned.isalpha():
            raise ValueError("currency_code must be a 3-letter ISO-4217 code")
        return cleaned


class _ResponseQualitySchema(BaseModel):
    dataLossFromOtherRow: bool = False
    subjectToThresholding: bool = False
    samplingMetadatas: list[dict[str, object] | str] = Field(
        default_factory=list[dict[str, object] | str]
    )
    dataTruncationReasons: list[str] = Field(default_factory=list)


class _Ga4RowSchema(BaseModel):
    date: date
    itemId: str = Field(max_length=255)
    itemVariant: str | None = Field(default=None, max_length=255)
    itemsViewed: int = Field(ge=0)
    itemsAddedToCart: int = Field(ge=0)
    itemsPurchased: int = Field(ge=0)
    itemRevenue: Decimal

    @field_validator("itemRevenue")
    @classmethod
    def _quantize_revenue(cls, value: Decimal) -> Decimal:
        return value.quantize(Decimal("0.01"))


class _Ga4ReportSchema(BaseModel):
    schema_version: Literal[1]
    report_definition: str = Field(min_length=1, max_length=64)
    property_code: str = Field(min_length=1, max_length=64)
    currency_code: str = Field(min_length=3, max_length=3)
    time_zone: str = Field(min_length=1, max_length=64)
    date_start: date
    date_end: date
    pagination_complete: bool
    row_count: int = Field(ge=0)
    response_quality: _ResponseQualitySchema = Field(default_factory=_ResponseQualitySchema)
    rows: list[_Ga4RowSchema]

    @field_validator("currency_code")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if len(cleaned) != 3 or not cleaned.isalpha():
            raise ValueError("currency_code must be a 3-letter ISO-4217 code")
        return cleaned


class AnalyticsIngestionService:
    """Validates, normalizes, and persists GA4 property configs and daily item reports."""

    def __init__(self, repository: AnalyticsIngestionRepository) -> None:
        self._repository = repository

    async def seed_properties_file(self, properties_path: Path) -> list[AnalyticsPropertyConfig]:
        """Seed or update GA4 property configurations from a local JSON file."""
        try:
            raw = json.loads(properties_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise AnalyticsValidationError(
                f"Failed to read properties file '{properties_path}': {exc}"
            ) from exc

        if not isinstance(raw, list):
            raise AnalyticsValidationError("Properties fixture must be a JSON array.")

        results: list[AnalyticsPropertyConfig] = []
        for entry in cast(list[object], raw):
            try:
                parsed = _PropertyConfigSchema.model_validate(entry)
            except ValidationError as exc:
                raise AnalyticsValidationError(
                    f"Invalid property configuration: {exc.errors()[0]['msg']}"
                ) from exc
            cfg = AnalyticsPropertyConfig(
                property_code=parsed.property_code,
                display_name=parsed.display_name,
                time_zone=parsed.time_zone,
                currency_code=parsed.currency_code,
                eligible_source_codes=tuple(
                    c.strip() for c in parsed.eligible_source_codes if c.strip()
                ),
                item_id_strategy=parsed.item_id_strategy,
                source_kind=parsed.source_kind,
                ga4_property_id=(
                    parsed.ga4_property_id.strip() if parsed.ga4_property_id else None
                ),
                lifecycle_status=parsed.lifecycle_status,
                is_preferred=parsed.is_preferred,
                config_version=parsed.config_version,
            )
            results.append(await self._repository.upsert_property(cfg))
        return results

    async def import_report_file(self, report_path: Path) -> Ga4ImportSummary:
        """Load a normalized GA4 report JSON file and import it atomically."""
        try:
            payload = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise AnalyticsValidationError(
                f"Failed to read GA4 report '{report_path}': {exc}"
            ) from exc

        if not isinstance(payload, dict):
            raise AnalyticsValidationError("GA4 report root JSON value must be an object.")

        return await self.import_report_payload(
            cast(dict[str, object], payload),
            fixture_name=report_path.name,
        )

    async def import_report_payload(
        self,
        payload: dict[str, object],
        *,
        fixture_name: str = "inline",
        fence: SyncExecutionFence | None = None,
    ) -> Ga4ImportSummary:
        """Validate and atomically import a complete GA4 report snapshot."""
        try:
            parsed = _Ga4ReportSchema.model_validate(payload)
        except ValidationError as exc:
            msg = f"GA4 report validation failed: {exc.errors()[0]['msg']}"
            await self._try_record_failure(payload, fixture_name, msg)
            raise AnalyticsValidationError(msg) from exc

        prop = await self._repository.get_property(parsed.property_code)
        if prop is None:
            raise AnalyticsNotFoundError(
                f"GA4 property '{parsed.property_code}' is not configured."
            )

        quality_meta: dict[str, object] = parsed.response_quality.model_dump()

        async def _fail(reason: str) -> None:
            await self._repository.record_failed_import(
                property_code=parsed.property_code,
                report_definition=parsed.report_definition,
                fixture_name=fixture_name,
                currency_code=parsed.currency_code,
                date_start=parsed.date_start,
                date_end=parsed.date_end,
                total_records=len(parsed.rows),
                quality_metadata=quality_meta,
                error_summary=reason,
            )

        if not parsed.pagination_complete:
            msg = "Incomplete GA4 report rejected: pagination_complete must be true."
            await _fail(msg)
            raise AnalyticsValidationError(msg)

        if parsed.row_count != len(parsed.rows):
            msg = (
                f"Row count mismatch: declared row_count={parsed.row_count}, "
                f"actual={len(parsed.rows)}."
            )
            await _fail(msg)
            raise AnalyticsValidationError(msg)

        if parsed.date_start > parsed.date_end:
            msg = (
                f"Invalid date window: date_start ({parsed.date_start}) "
                f"> date_end ({parsed.date_end})."
            )
            await _fail(msg)
            raise AnalyticsValidationError(msg)

        if parsed.currency_code != prop.currency_code:
            msg = (
                f"Currency mismatch for '{prop.property_code}': expected '{prop.currency_code}', "
                f"got '{parsed.currency_code}'."
            )
            await _fail(msg)
            raise AnalyticsValidationError(msg)

        if parsed.time_zone != prop.time_zone:
            msg = (
                f"Time zone mismatch for '{prop.property_code}': expected '{prop.time_zone}', "
                f"got '{parsed.time_zone}'."
            )
            await _fail(msg)
            raise AnalyticsValidationError(msg)

        seen_keys: set[tuple[date, str, str, str]] = set()
        normalized_facts: list[NormalizedGa4FactInput] = []

        for row in parsed.rows:
            if row.date < parsed.date_start or row.date > parsed.date_end:
                msg = (
                    f"Row date {row.date} falls outside declared window "
                    f"{parsed.date_start}..{parsed.date_end}."
                )
                await _fail(msg)
                raise AnalyticsValidationError(msg)

            cleaned_item_id = row.itemId.strip()
            norm_variant = normalize_ga4_item_variant(row.itemVariant)
            grain_key = (row.date, cleaned_item_id, norm_variant, parsed.currency_code)
            if grain_key in seen_keys:
                msg = (
                    f"Duplicate reporting key in snapshot: date={row.date}, "
                    f"itemId='{cleaned_item_id}', itemVariant='{norm_variant}'."
                )
                await _fail(msg)
                raise AnalyticsValidationError(msg)
            seen_keys.add(grain_key)

            content_hash = compute_ga4_fact_content_hash(
                report_date=row.date,
                item_id=cleaned_item_id,
                normalized_item_variant=norm_variant,
                currency_code=parsed.currency_code,
                items_viewed=row.itemsViewed,
                items_added_to_cart=row.itemsAddedToCart,
                items_purchased=row.itemsPurchased,
                item_revenue=row.itemRevenue,
            )
            normalized_facts.append(
                NormalizedGa4FactInput(
                    report_date=row.date,
                    item_id=cleaned_item_id,
                    item_variant=row.itemVariant,
                    normalized_item_variant=norm_variant,
                    currency_code=parsed.currency_code,
                    items_viewed=row.itemsViewed,
                    items_added_to_cart=row.itemsAddedToCart,
                    items_purchased=row.itemsPurchased,
                    item_revenue=row.itemRevenue,
                    content_hash=content_hash,
                )
            )

        try:
            if fence is not None:
                return await self._repository.import_report_snapshot(
                    property_code=parsed.property_code,
                    report_definition=parsed.report_definition,
                    fixture_name=fixture_name,
                    currency_code=parsed.currency_code,
                    date_start=parsed.date_start,
                    date_end=parsed.date_end,
                    quality_metadata=quality_meta,
                    facts=normalized_facts,
                    fence=fence,
                )
            return await self._repository.import_report_snapshot(
                property_code=parsed.property_code,
                report_definition=parsed.report_definition,
                fixture_name=fixture_name,
                currency_code=parsed.currency_code,
                date_start=parsed.date_start,
                date_end=parsed.date_end,
                quality_metadata=quality_meta,
                facts=normalized_facts,
            )
        except Exception as exc:
            await _fail(f"Persistence failed: {type(exc).__name__}")
            raise

    async def _try_record_failure(
        self,
        payload: dict[str, object],
        fixture_name: str,
        error_summary: str,
    ) -> None:
        raw_prop = payload.get("property_code")
        if not isinstance(raw_prop, str) or not raw_prop.strip():
            return
        prop = await self._repository.get_property(raw_prop.strip())
        if prop is None:
            return
        raw_rows = payload.get("rows")
        total = len(cast(list[object], raw_rows)) if isinstance(raw_rows, list) else 0
        raw_def = payload.get("report_definition")
        report_def = raw_def if isinstance(raw_def, str) and raw_def.strip() else "unknown"
        raw_curr = payload.get("currency_code")
        currency = (
            raw_curr.strip().upper()
            if isinstance(raw_curr, str) and len(raw_curr.strip()) == 3
            else prop.currency_code
        )
        today = date.today()
        await self._repository.record_failed_import(
            property_code=prop.property_code,
            report_definition=report_def[:64],
            fixture_name=fixture_name,
            currency_code=currency,
            date_start=today,
            date_end=today,
            total_records=total,
            quality_metadata={},
            error_summary=error_summary,
        )
