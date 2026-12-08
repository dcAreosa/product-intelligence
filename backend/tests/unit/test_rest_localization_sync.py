"""Unit tests for automated WooCommerce/WPML REST localization acquisition."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import httpx
import pytest

from product_intelligence.application.localization_sync import LocalizationSyncService
from product_intelligence.domain.gsc import GscValidationError
from product_intelligence.domain.localization import (
    LocalizationSnapshot,
    LocalizationSyncRepository,
    LocalizationSyncSummary,
    SourceProductLocalizationSeed,
)
from product_intelligence.domain.woocommerce import (
    WooCommerceBatchProductClient,
    WooCommerceSourceConfig,
    WooCommerceTransportError,
)
from product_intelligence.infrastructure.woocommerce.client import HttpxWooCommerceClient


class _FakeLocalizationRepo(LocalizationSyncRepository):
    def __init__(self, seeds: Sequence[SourceProductLocalizationSeed]) -> None:
        self._seeds = tuple(seeds)
        self.synced_snapshots: list[tuple[LocalizationSnapshot, bool]] = []
        self.list_calls: list[tuple[str, str, int | None]] = []

    async def list_primary_products_for_localization(
        self,
        source_code: str,
        *,
        primary_language: str,
        limit: int | None = None,
    ) -> tuple[SourceProductLocalizationSeed, ...]:
        self.list_calls.append((source_code, primary_language, limit))
        return self._seeds[:limit] if limit is not None else self._seeds

    async def sync_localization_snapshot(
        self,
        snapshot: LocalizationSnapshot,
        *,
        dry_run: bool = False,
        fence: object | None = None,
    ) -> LocalizationSyncSummary:
        self.synced_snapshots.append((snapshot, dry_run))
        return LocalizationSyncSummary(
            run_id=0 if dry_run else len(self.synced_snapshots),
            source_code=snapshot.source_code,
            snapshot_id=snapshot.snapshot_id,
            snapshot_mode=snapshot.snapshot_mode,
            status="succeeded",
            primary_validated=len(snapshot.primary_products),
            primary_missing=0,
            records_total=len(snapshot.translations),
            records_created=len(snapshot.translations),
            records_updated=0,
            records_unchanged=0,
            records_deactivated=0,
            records_skipped=0,
            records_conflicted=0,
            dry_run=dry_run,
        )


class _FakeWooClient(WooCommerceBatchProductClient):
    def __init__(
        self,
        responses_by_lang: dict[str, list[dict[str, object]]],
        *,
        fail_langs: set[str] | None = None,
    ) -> None:
        self._responses_by_lang = responses_by_lang
        self._fail_langs = fail_langs or set()
        self.batch_calls: list[tuple[str, tuple[str, ...]]] = []

    async def fetch_products_by_ids(
        self,
        *,
        post_ids: Sequence[str],
        language: str,
        fields: Sequence[str] | None = None,
    ) -> Sequence[dict[str, object]]:
        self.batch_calls.append((language, tuple(post_ids)))
        if language in self._fail_langs:
            raise WooCommerceTransportError(f"Simulated timeout for lang={language}")
        requested = set(post_ids)
        return [
            item
            for item in self._responses_by_lang.get(language, [])
            if str(item.get("id")) in requested
        ]


@pytest.mark.asyncio
async def test_httpx_fetch_products_by_ids_sends_expected_query_params() -> None:
    captured_params: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_params.append(dict(request.url.params))
        return httpx.Response(
            200,
            json=[
                {
                    "id": 2001,
                    "slug": "produit-fr",
                    "permalink": "https://store.example/fr/produit/produit-fr/",
                    "status": "publish",
                    "lang": "fr",
                    "translations": {"es": "1001", "fr": "2001"},
                }
            ],
        )

    client = HttpxWooCommerceClient(
        WooCommerceSourceConfig(
            source_code="zoca_woocommerce",
            source_name="Zoca",
            base_url="https://store.example",
            consumer_key="ck_test",
            consumer_secret="cs_test",
        ),
        transport=httpx.MockTransport(handler),
    )
    items = await client.fetch_products_by_ids(post_ids=["2001", "2002"], language="fr")
    assert len(items) == 1
    assert captured_params[0]["include"] == "2001,2002"
    assert captured_params[0]["per_page"] == "2"
    assert captured_params[0]["lang"] == "fr"
    assert captured_params[0]["wpml_language"] == "fr"
    assert captured_params[0]["status"] == "any"
    assert captured_params[0]["_fields"] == "id,slug,permalink,status,lang,translations"


@pytest.mark.asyncio
async def test_httpx_fetch_products_by_ids_rejects_oversized_batch() -> None:
    client = HttpxWooCommerceClient(
        WooCommerceSourceConfig(
            source_code="zoca_woocommerce",
            source_name="Zoca",
            base_url="https://store.example",
            consumer_key="ck_test",
            consumer_secret="cs_test",
        )
    )
    with pytest.raises(ValueError, match="must not exceed 100"):
        await client.fetch_products_by_ids(
            post_ids=[str(i) for i in range(101)],
            language="fr",
        )


@pytest.mark.asyncio
async def test_rest_sync_supports_configurable_primary_language_and_batching() -> None:
    seeds = [
        SourceProductLocalizationSeed(
            external_id="100",
            permalink="https://store.example/product/item-a/",
            status="publish",
            language_code="en",
            translations_map={"en": "100", "fr": "201", "de": "301"},
        ),
        SourceProductLocalizationSeed(
            external_id="101",
            permalink="https://store.example/product/item-b/",
            status="publish",
            language_code="en",
            translations_map={"en": "101", "fr": "202", "de": "302"},
        ),
    ]
    repo = _FakeLocalizationRepo(seeds)
    woo = _FakeWooClient(
        {
            "fr": [
                {
                    "id": 201,
                    "permalink": "https://store.example/fr/produit/item-a-fr/",
                    "status": "publish",
                    "lang": "fr",
                    "translations": {"en": "100", "fr": "201"},
                },
                {
                    "id": 202,
                    "permalink": "https://store.example/fr/produit/item-b-fr/",
                    "status": "draft",
                    "lang": "fr",
                    "translations": {"en": "101", "fr": "202"},
                },
            ],
            "de": [
                {
                    "id": 301,
                    "permalink": "https://store.example/de/produkt/item-a-de/",
                    "status": "publish",
                    "lang": "de",
                    "translations": {"en": "100", "de": "301"},
                },
                {
                    "id": 302,
                    "permalink": "https://store.example/de/produkt/item-b-de/",
                    "status": "trash",
                    "lang": "de",
                    "translations": {"en": "101", "de": "302"},
                },
            ],
        }
    )
    service = LocalizationSyncService(repo)
    report = await service.sync_from_woocommerce_rest(
        woo_client=woo,
        source_code="example_store",
        snapshot_id="snap-en-1",
        snapshot_mode="complete",
        allowed_hosts=["store.example"],
        primary_language="en",
        batch_size=1,
    )

    assert report.status == "succeeded"
    assert report.acquisition_complete is True
    assert report.primary_language == "en"
    assert report.api_batches_executed == 4  # 2 langs x 2 batches of size 1
    assert report.requested_translation_ids == 4
    assert report.returned_translation_ids == 4
    assert report.unpublished_translations == 2  # draft + trash
    assert report.validated_translations == 2  # only publish translations become active aliases
    assert len(repo.synced_snapshots) == 1
    snap, dry_run = repo.synced_snapshots[0]
    assert dry_run is False
    assert snap.primary_language == "en"
    assert all(t.localized_post_status == "publish" for t in snap.translations)
    assert all(t.wpml_trid is None for t in snap.translations)
    assert all(t.verification_method == "wcml_rest_translations" for t in snap.translations)
    assert any(t.provenance == "wcml_rest:en:100:post:201" for t in snap.translations)


@pytest.mark.asyncio
async def test_rest_sync_unpublished_translations_do_not_trigger_fallback_urls() -> None:
    seeds = [
        SourceProductLocalizationSeed(
            external_id="1001",
            permalink="https://zoca.es/producto/p1/",
            status="publish",
            language_code="es",
            translations_map={"es": "1001", "fr": "2001", "it": "3001"},
        ),
    ]
    repo = _FakeLocalizationRepo(seeds)
    woo = _FakeWooClient(
        {
            "fr": [
                {
                    "id": 2001,
                    "permalink": "https://zoca.es/fr/produit/p1-draft/",
                    "status": "draft",
                    "lang": "fr",
                    "translations": {"es": "1001", "fr": "2001"},
                }
            ],
            "it": [
                {
                    "id": 3001,
                    "permalink": "https://zoca.es/it/producto/p1-private/",
                    "status": "private",
                    "lang": "it",
                    "translations": {"es": "1001", "it": "3001"},
                }
            ],
        }
    )
    service = LocalizationSyncService(repo)
    report = await service.sync_from_woocommerce_rest(
        woo_client=woo,
        source_code="zoca_woocommerce",
        snapshot_id="snap-unpub-1",
        snapshot_mode="complete",
        allowed_hosts=["zoca.es"],
        base_url="https://zoca.es",
        display_as_translated_languages=["fr", "it", "en"],
    )
    assert report.status == "succeeded"
    assert report.unpublished_translations == 2
    assert report.missing_or_unresolved_ids == ()
    snap, _ = repo.synced_snapshots[0]
    # fr/it are unpublished (not missing), so ONLY genuinely untranslated 'en' gets fallback
    assert [t.language_code for t in snap.translations] == ["en"]
    assert snap.translations[0].alias_type == "wpml_display_fallback"


@pytest.mark.asyncio
async def test_rest_sync_aborts_complete_mode_on_missing_id_or_reciprocal_conflict() -> None:
    seeds = [
        SourceProductLocalizationSeed(
            external_id="1001",
            permalink="https://zoca.es/producto/p1/",
            status="publish",
            language_code="es",
            translations_map={"es": "1001", "fr": "2001", "en": "3001"},
        ),
    ]
    repo = _FakeLocalizationRepo(seeds)
    woo = _FakeWooClient(
        {
            # 2001 returns wrong reciprocal primary (9999 instead of 1001)
            "fr": [
                {
                    "id": 2001,
                    "permalink": "https://zoca.es/fr/produit/p1-fr/",
                    "status": "publish",
                    "lang": "fr",
                    "translations": {"es": "9999", "fr": "2001"},
                }
            ],
            # 3001 missing from response
            "en": [],
        }
    )
    service = LocalizationSyncService(repo)
    report = await service.sync_from_woocommerce_rest(
        woo_client=woo,
        source_code="zoca_woocommerce",
        snapshot_id="snap-fail-1",
        snapshot_mode="complete",
        allowed_hosts=["zoca.es"],
    )

    assert report.status == "aborted_incomplete"
    assert report.acquisition_complete is False
    assert report.missing_or_unresolved_ids == ("3001",)
    assert any("reciprocal_mismatch" in c for c in report.conflicting_relationships)
    assert repo.synced_snapshots == []  # Zero DB writes / no unsafe deactivation


@pytest.mark.asyncio
async def test_rest_sync_aborts_complete_mode_on_failed_batch_and_cross_primary_claim() -> None:
    seeds = [
        SourceProductLocalizationSeed(
            external_id="1001",
            permalink="https://zoca.es/producto/p1/",
            status="publish",
            language_code="es",
            translations_map={"es": "1001", "fr": "2001", "it": "4001"},
        ),
        SourceProductLocalizationSeed(
            external_id="1002",
            permalink="https://zoca.es/producto/p2/",
            status="publish",
            language_code="es",
            translations_map={"es": "1002", "fr": "2001"},  # duplicate claim on 2001
        ),
    ]
    repo = _FakeLocalizationRepo(seeds)
    woo = _FakeWooClient({}, fail_langs={"it"})
    service = LocalizationSyncService(repo)
    report = await service.sync_from_woocommerce_rest(
        woo_client=woo,
        source_code="zoca_woocommerce",
        snapshot_id="snap-fail-2",
        snapshot_mode="complete",
        allowed_hosts=["zoca.es"],
    )

    assert report.status == "aborted_incomplete"
    assert report.failed_batches == 1
    assert any("claimed by multiple primaries" in c for c in report.conflicting_relationships)
    assert repo.synced_snapshots == []


@pytest.mark.asyncio
async def test_json_snapshot_still_requires_wpml_trid_for_db_snapshot_provenance(
    tmp_path: Path,
) -> None:
    repo = _FakeLocalizationRepo([])
    service = LocalizationSyncService(repo)
    bad_json = tmp_path / "bad.json"
    bad_json.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "source_code": "zoca_woocommerce",
                "snapshot_id": "bad-db-snap",
                "snapshot_mode": "partial",
                "allowed_hosts": ["zoca.es"],
                "primary_products": [],
                "translations": [
                    {
                        "primary_external_id": "1001",
                        "wpml_trid": None,
                        "language_code": "fr",
                        "localized_post_id": "2001",
                        "localized_permalink": "https://zoca.es/fr/produit/p1/",
                        "localized_post_status": "publish",
                        "alias_type": "wpml_translation",
                        "verification_method": "wpml_trid_db_snapshot",
                        "provenance": "wpml_trid:missing",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(GscValidationError, match="wpml_trid is required"):
        await service.sync_from_json_file(bad_json)
