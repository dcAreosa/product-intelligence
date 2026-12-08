from collections.abc import Sequence
from decimal import Decimal

import pytest

from product_intelligence.application.product_ingestion import ProductIngestionService
from product_intelligence.domain.products import (
    CatalogDiffReport,
    IngestionSummary,
    NormalizedProductInput,
    ProductIngestionRepository,
    ProductValidationError,
    SourceDescriptor,
    compute_product_content_hash,
    normalize_sku,
)


class _RecordingRepo(ProductIngestionRepository):
    def __init__(self) -> None:
        self.imported: list[NormalizedProductInput] = []
        self.failed_runs: list[tuple[str, str]] = []

    async def import_batch(
        self,
        source: SourceDescriptor,
        fixture_name: str,
        products: Sequence[NormalizedProductInput],
        *,
        records_skipped: int = 0,
        complete_scope: tuple[str, str] | None = None,
        fence: object | None = None,
    ) -> IngestionSummary:
        self.imported = list(products)
        return IngestionSummary(
            run_id=1,
            source_code=source.code,
            status="succeeded",
            records_total=len(products),
            records_created=len(products),
            records_updated=0,
            records_unchanged=0,
            records_skipped=records_skipped,
        )

    async def preview_import_diff(
        self,
        source_code: str,
        products: Sequence[NormalizedProductInput],
        *,
        complete_scope: tuple[str, str] | None = None,
    ) -> CatalogDiffReport:
        return CatalogDiffReport(
            source_code=source_code,
            incoming_total=len(products),
            created_external_ids=tuple(p.external_id for p in products),
            changed_external_ids=(),
            unchanged_external_ids=(),
            deactivated_candidate_external_ids=(),
            missing_existing_external_ids=(),
            dry_run=True,
        )

    async def record_failed_run(
        self,
        source: SourceDescriptor,
        fixture_name: str,
        total_records: int,
        error_summary: str,
    ) -> int:
        self.failed_runs.append((source.code, error_summary))
        return 99


def test_normalize_sku_trims_and_converts_blank_to_none() -> None:
    assert normalize_sku("  SKU-101  ") == "SKU-101"
    assert normalize_sku("   ") is None
    assert normalize_sku(None) is None


def test_compute_product_content_hash_is_deterministic() -> None:
    hash_a = compute_product_content_hash(
        sku="SKU-1",
        title="Headphones",
        status="publish",
        product_type="simple",
        price_amount=Decimal("99.50"),
        currency="EUR",
        stock_status="instock",
        category_name="Audio",
        permalink=None,
    )
    hash_b = compute_product_content_hash(
        sku="SKU-1",
        title="Headphones",
        status="publish",
        product_type="simple",
        price_amount=Decimal("99.5"),
        currency="EUR",
        stock_status="instock",
        category_name="Audio",
        permalink=None,
    )
    assert hash_a == hash_b


def test_extract_categories_from_payload_and_hash_sensitivity() -> None:
    from product_intelligence.domain.products import extract_categories_from_payload

    cats = extract_categories_from_payload(
        category_name="Ordenadores",
        raw_payload={
            "categories": [
                {"id": 2217, "name": "Ordenadores", "slug": "ordenadores-es"},
                {"id": 48, "name": "Kits PC", "slug": "kits-pc-es"},
                {"id": 2217, "name": "Ordenadores", "slug": "ordenadores-es"},
            ]
        },
    )
    assert len(cats) == 2
    assert cats[0].external_category_id == "2217"
    assert cats[0].is_primary is True
    assert cats[0].is_authoritative_id is True
    assert cats[1].external_category_id == "48"
    assert cats[1].is_primary is False

    h1 = compute_product_content_hash(
        sku="SKU-1",
        title="PC",
        status="publish",
        product_type="simple",
        price_amount=Decimal("200.00"),
        currency="EUR",
        stock_status="instock",
        category_name="Ordenadores",
        categories=(cats[0],),
        permalink=None,
    )
    h2 = compute_product_content_hash(
        sku="SKU-1",
        title="PC",
        status="publish",
        product_type="simple",
        price_amount=Decimal("200.00"),
        currency="EUR",
        stock_status="instock",
        category_name="Ordenadores",
        categories=cats,
        permalink=None,
    )
    assert h1 != h2

    fallback = extract_categories_from_payload(category_name="Audio", raw_payload={})
    assert len(fallback) == 1
    assert fallback[0].external_category_id == "name:Audio"
    assert fallback[0].is_authoritative_id is False


async def test_service_normalizes_valid_payload() -> None:
    repo = _RecordingRepo()
    service = ProductIngestionService(repo)
    summary = await service.import_payload(
        {
            "source": {
                "code": "woo_test",
                "name": "Woo Test",
                "source_type": "woocommerce",
            },
            "products": [
                {
                    "external_id": 42,
                    "sku": "  ",
                    "title": "  Studio Mic  ",
                    "status": "publish",
                    "product_type": "simple",
                    "price_amount": "120.5",
                    "currency": "eur",
                    "stock_status": "instock",
                }
            ],
        },
        fixture_name="unit.json",
    )
    assert summary.records_created == 1
    assert repo.imported[0].external_id == "42"
    assert repo.imported[0].sku is None
    assert repo.imported[0].title == "Studio Mic"
    assert repo.imported[0].currency == "EUR"
    assert repo.imported[0].price_amount == Decimal("120.50")


async def test_service_rejects_negative_price_and_records_failure() -> None:
    repo = _RecordingRepo()
    service = ProductIngestionService(repo)
    with pytest.raises(ProductValidationError):
        await service.import_payload(
            {
                "source": {
                    "code": "woo_test",
                    "name": "Woo Test",
                    "source_type": "woocommerce",
                },
                "products": [
                    {
                        "external_id": "1",
                        "title": "Bad Price",
                        "status": "publish",
                        "price_amount": "-5.00",
                    }
                ],
            }
        )
    assert len(repo.failed_runs) == 1
    assert repo.imported == []


async def test_service_rejects_duplicate_external_id_in_same_batch() -> None:
    repo = _RecordingRepo()
    service = ProductIngestionService(repo)
    with pytest.raises(ProductValidationError, match="Duplicate external_id"):
        await service.import_payload(
            {
                "source": {
                    "code": "woo_test",
                    "name": "Woo Test",
                    "source_type": "woocommerce",
                },
                "products": [
                    {"external_id": "10", "title": "First", "status": "publish"},
                    {"external_id": "10", "title": "Second", "status": "publish"},
                ],
            }
        )
    assert len(repo.failed_runs) == 1
