import json
from decimal import Decimal
from pathlib import Path
from typing import cast

from pydantic import BaseModel, Field, ValidationError, field_validator

from product_intelligence.domain.products import (
    IngestionSummary,
    NormalizedProductInput,
    ProductIngestionRepository,
    ProductStatus,
    ProductType,
    ProductValidationError,
    SourceDescriptor,
    StockStatus,
    compute_product_content_hash,
    extract_primary_image_from_payload,
    normalize_media_host,
    normalize_optional_code,
    normalize_sku,
    normalize_variant_attributes,
)


class _FixtureSourceSchema(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    source_type: str = Field(min_length=1, max_length=32)
    canonical_hosts: list[str] = Field(default_factory=list)
    local_hosts: list[str] = Field(default_factory=list)
    media_delivery_host: str | None = Field(default=None, max_length=255)

    @field_validator("code", "name", "source_type")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be empty")
        return cleaned


class _FixtureProductSchema(BaseModel):
    external_id: str | int
    sku: str | None = Field(default=None, max_length=128)
    gtin: str | None = Field(default=None, max_length=64)
    mpn: str | None = Field(default=None, max_length=128)
    parent_external_id: str | int | None = None
    variant_attributes: dict[str, str] | None = None
    title: str = Field(min_length=1, max_length=255)
    status: ProductStatus
    product_type: ProductType = "simple"
    price_amount: Decimal | None = Field(default=None, ge=Decimal("0.00"))
    currency: str = Field(default="EUR", min_length=3, max_length=3)
    stock_status: StockStatus = "instock"
    category_name: str | None = Field(default=None, max_length=128)
    permalink: str | None = Field(default=None, max_length=512)
    primary_image_url: str | None = Field(default=None, max_length=1024)
    primary_thumbnail_url: str | None = Field(default=None, max_length=1024)
    primary_image_alt: str | None = Field(default=None, max_length=255)
    primary_image_external_id: str | None = Field(default=None, max_length=128)

    @field_validator("external_id")
    @classmethod
    def _normalize_external_id(cls, value: str | int) -> str:
        cleaned = str(value).strip()
        if not cleaned or len(cleaned) > 128:
            raise ValueError("external_id must be 1..128 characters")
        return cleaned

    @field_validator("title")
    @classmethod
    def _strip_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be empty")
        return cleaned

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if len(cleaned) != 3 or not cleaned.isalpha():
            raise ValueError("currency must be a 3-letter ISO-4217 code")
        return cleaned

    @field_validator("price_amount")
    @classmethod
    def _quantize_price(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        return value.quantize(Decimal("0.01"))

    @field_validator("category_name", "permalink")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None


class _FixtureFileSchema(BaseModel):
    source: _FixtureSourceSchema
    products: list[_FixtureProductSchema] = Field(min_length=1)


class ProductIngestionService:
    """Validates, normalizes, and persists source product batches atomically."""

    def __init__(self, repository: ProductIngestionRepository) -> None:
        self._repository = repository

    async def import_fixture_file(self, fixture_path: Path) -> IngestionSummary:
        """Load a JSON fixture from disk and import its products."""
        try:
            raw_text = fixture_path.read_text(encoding="utf-8")
            payload = json.loads(raw_text)
        except (OSError, json.JSONDecodeError) as exc:
            raise ProductValidationError(f"Failed to read fixture '{fixture_path}': {exc}") from exc

        if not isinstance(payload, dict):
            raise ProductValidationError("Fixture root JSON value must be an object.")

        return await self.import_payload(
            cast(dict[str, object], payload),
            fixture_name=fixture_path.name,
        )

    async def import_payload(
        self,
        payload: dict[str, object],
        *,
        fixture_name: str = "inline",
    ) -> IngestionSummary:
        """Validate, normalize, and persist a product fixture payload."""
        source_hint = self._extract_source_hint(payload)
        raw_products = payload.get("products")
        total_hint = len(cast(list[object], raw_products)) if isinstance(raw_products, list) else 0

        try:
            parsed = _FixtureFileSchema.model_validate(payload)
        except ValidationError as exc:
            message = f"Fixture validation failed: {exc.errors()[0]['msg']}"
            if source_hint is not None:
                await self._repository.record_failed_run(
                    source=source_hint,
                    fixture_name=fixture_name,
                    total_records=total_hint,
                    error_summary=message,
                )
            raise ProductValidationError(message) from exc

        media_delivery_host = normalize_media_host(parsed.source.media_delivery_host)
        source = SourceDescriptor(
            code=parsed.source.code,
            name=parsed.source.name,
            source_type=parsed.source.source_type,
            canonical_hosts=tuple(parsed.source.canonical_hosts),
            local_hosts=tuple(parsed.source.local_hosts),
            media_delivery_host=media_delivery_host,
        )

        seen_external_ids: set[str] = set()
        normalized_items: list[NormalizedProductInput] = []
        raw_list = payload.get("products")
        raw_records: list[dict[str, object]] = (
            [
                cast(dict[str, object], item)
                for item in cast(list[object], raw_list)
                if isinstance(item, dict)
            ]
            if isinstance(raw_list, list)
            else []
        )

        for idx, item in enumerate(parsed.products):
            ext_id = str(item.external_id)
            if ext_id in seen_external_ids:
                message = f"Duplicate external_id '{ext_id}' for source '{source.code}' in fixture."
                await self._repository.record_failed_run(
                    source=source,
                    fixture_name=fixture_name,
                    total_records=len(parsed.products),
                    error_summary=message,
                )
                raise ProductValidationError(message)
            seen_external_ids.add(ext_id)

            sku = normalize_sku(item.sku)
            gtin = normalize_optional_code(item.gtin)
            mpn = normalize_optional_code(item.mpn)
            parent_external_id = (
                normalize_optional_code(str(item.parent_external_id))
                if item.parent_external_id is not None
                else None
            )
            variant_attributes = normalize_variant_attributes(item.variant_attributes)
            raw_record = raw_records[idx] if idx < len(raw_records) else {}
            primary_image, _ = extract_primary_image_from_payload(
                raw_record,
                local_hosts=source.local_hosts,
                media_delivery_host=source.media_delivery_host,
            )
            content_hash = compute_product_content_hash(
                sku=sku,
                gtin=gtin,
                mpn=mpn,
                parent_external_id=parent_external_id,
                variant_attributes=variant_attributes,
                title=item.title,
                status=item.status,
                product_type=item.product_type,
                price_amount=item.price_amount,
                currency=item.currency,
                stock_status=item.stock_status,
                category_name=item.category_name,
                permalink=item.permalink,
                primary_image_url=primary_image.image_url,
                primary_thumbnail_url=primary_image.thumbnail_url,
                primary_image_alt=primary_image.alt,
                primary_image_external_id=primary_image.external_id,
                local_hosts=source.local_hosts,
                media_delivery_host=source.media_delivery_host,
            )
            normalized_items.append(
                NormalizedProductInput(
                    external_id=ext_id,
                    sku=sku,
                    gtin=gtin,
                    mpn=mpn,
                    parent_external_id=parent_external_id,
                    variant_attributes=variant_attributes,
                    title=item.title,
                    status=item.status,
                    product_type=item.product_type,
                    price_amount=item.price_amount,
                    currency=item.currency,
                    stock_status=item.stock_status,
                    category_name=item.category_name,
                    permalink=item.permalink,
                    primary_image_url=primary_image.image_url,
                    primary_thumbnail_url=primary_image.thumbnail_url,
                    primary_image_alt=primary_image.alt,
                    primary_image_external_id=primary_image.external_id,
                    content_hash=content_hash,
                    raw_payload=raw_record,
                )
            )

        try:
            return await self._repository.import_batch(
                source=source,
                fixture_name=fixture_name,
                products=normalized_items,
            )
        except Exception as exc:
            await self._repository.record_failed_run(
                source=source,
                fixture_name=fixture_name,
                total_records=len(normalized_items),
                error_summary=f"Persistence failed: {type(exc).__name__}",
            )
            raise

    @staticmethod
    def _extract_source_hint(payload: dict[str, object]) -> SourceDescriptor | None:
        raw_source = payload.get("source")
        if not isinstance(raw_source, dict):
            return None
        try:
            parsed = _FixtureSourceSchema.model_validate(raw_source)
        except ValidationError:
            return None
        return SourceDescriptor(
            code=parsed.code,
            name=parsed.name,
            source_type=parsed.source_type,
            canonical_hosts=tuple(parsed.canonical_hosts),
            local_hosts=tuple(parsed.local_hosts),
        )
