"""Pure domain contracts, URL normalization, and deterministic attribution for GSC analytics."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Protocol
from urllib.parse import parse_qsl, urlencode, urlparse

from product_intelligence.domain.localization import DEFAULT_LOCALIZED_PRODUCT_PATH_PREFIXES
from product_intelligence.domain.products import IngestionStatus
from product_intelligence.domain.sync import SyncExecutionFence

ACTIVE_GSC_REPORT_DEFINITION: str = "daily_page_web_final_v1"
GSC_SEARCH_TYPE_WEB: GscSearchType = "web"
GSC_DATA_STATE_FINAL: GscDataState = "final"
GSC_MAX_ROW_LIMIT: int = 25000

GscSearchType = Literal["web", "image", "video", "news", "discover", "googleNews"]
GscDataState = Literal["final", "all"]
GscPropertySourceKind = Literal["synthetic", "gsc_api"]
GscAliasType = Literal[
    "wpml_translation",
    "wpml_display_fallback",
    "historical_redirect",
    "canonical_alias",
]
GscUrlClassification = Literal[
    "matched_product",
    "unmatched_potential_product",
    "ambiguous",
    "recognized_non_product",
    "other_unresolved",
]
GscMatchKind = Literal[
    "direct_permalink",
    "wpml_translation",
    "wpml_display_fallback",
    "historical_redirect",
    "canonical_alias",
]

_TRACKING_QUERY_PARAMS: frozenset[str] = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "utm_id",
        "gclid",
        "gbraid",
        "wbraid",
        "gad_source",
        "gad_campaignid",
        "fbclid",
        "msclkid",
        "_gl",
    }
)

_NON_PRODUCT_PREFIXES: tuple[str, ...] = (
    "/categoria-producto/",
    "/en/categoria-producto/",
    "/fr/categorie-produit/",
    "/it/categoria-prodotto/",
    "/pt-pt/categoria-produto/",
    "/marca/",
    "/en/brand/",
    "/fr/marque/",
    "/it/marchio/",
    "/pt-pt/marca/",
    "/ordenadores/",
    "/portatiles/",
    "/componentes/",
    "/impresoras/",
    "/tpv/",
    "/perifericos/",
    "/redes/",
    "/monitores/",
    "/servidores/",
    "/en/refurbished-laptops/",
    "/en/refurbished-computers/",
    "/en/components/",
    "/en/peripherals/",
    "/en/printers/",
    "/en/networks/",
    "/en/pos/",
    "/en/servers/",
    "/fr/ordinateurs-portables/",
    "/fr/ordinateurs-de-bureau/",
    "/fr/composants/",
    "/fr/tpv/",
    "/it/computer-ricondizionati/",
    "/pt-pt/computadores/",
    "/pt-pt/servidores-pt/",
    "/pt-pt/monitores/",
    "/pt-pt/tablets/",
    "/outlet/",
    "/blog/",
    "/contacto/",
    "/contact/",
    "/carrito/",
    "/finalizar-compra/",
    "/mi-cuenta/",
    "/tienda/",
    "/black-friday/",
    "/page/",
)

_NON_PRODUCT_EXACT_PATHS: frozenset[str] = frozenset(
    {
        "/",
        "/en/",
        "/fr/",
        "/it/",
        "/pt-pt/",
        "/quienes-somos/",
        "/sobre-nosotros/",
        "/aviso-legal/",
        "/politica-de-privacidad/",
        "/politica-de-cookies/",
        "/condiciones-de-venta/",
        "/garantia/",
        "/envios/",
        "/formas-de-pago/",
        "/faq/",
        "/preguntas-frecuentes/",
    }
)


class GscValidationError(ValueError):
    """Raised when a GSC property, alias, or report payload fails validation."""


class GscNotFoundError(LookupError):
    """Raised when a requested GSC property does not exist."""


class GscConflictError(ValueError):
    """Raised when a URL alias conflicts with an existing product mapping."""


def is_potential_product_path(
    normalized_path: str,
    *,
    prefixes: Sequence[str] = DEFAULT_LOCALIZED_PRODUCT_PATH_PREFIXES,
) -> bool:
    """Return True when a normalized store path matches configured store product prefixes."""
    return any(normalized_path.startswith(prefix) for prefix in prefixes)


@dataclass(frozen=True, slots=True)
class GscUrlAggregateRow:
    """SQL-aggregated GSC metrics per distinct raw page URL within a reporting window."""

    raw_page_url: str
    normalized_path: str
    observation_rows: int
    clicks: int
    impressions: int
    position_impressions_sum: Decimal


@dataclass(frozen=True, slots=True)
class GscDailyAggregateRow:
    """SQL-aggregated GSC daily metrics across all URLs for trend visualization."""

    report_date: date
    observation_rows: int
    distinct_urls: int
    clicks: int
    impressions: int
    position_impressions_sum: Decimal


@dataclass(frozen=True, slots=True)
class NormalizedUrlResult:
    """Deterministic URL normalization output with explicit host verification."""

    raw_url: str
    scheme: str
    host: str
    normalized_path: str
    structural_query: str
    host_allowed: bool


def normalize_url_for_store(
    raw_url: str,
    *,
    allowed_hosts: frozenset[str],
) -> NormalizedUrlResult:
    """Normalize URL path/query/fragment while enforcing host membership and path case."""
    cleaned = raw_url.strip()
    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    path = parsed.path or "/"
    if not path.startswith("/"):
        path = "/" + path
    if path != "/" and not path.endswith("/"):
        path = path + "/"

    kept_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_QUERY_PARAMS
    ]
    structural_query = urlencode(sorted(kept_params))
    host_allowed = scheme in {"http", "https"} and bool(host) and host in allowed_hosts
    return NormalizedUrlResult(
        raw_url=cleaned,
        scheme=scheme,
        host=host,
        normalized_path=path,
        structural_query=structural_query,
        host_allowed=host_allowed,
    )


def compute_gsc_fact_content_hash(
    *,
    report_date: date,
    search_type: str,
    raw_page_url: str,
    clicks: int,
    impressions: int,
    reported_position: Decimal,
) -> str:
    """Compute a deterministic SHA-256 hash over a normalized GSC daily page fact."""
    payload = {
        "report_date": report_date.isoformat(),
        "search_type": search_type,
        "raw_page_url": raw_page_url,
        "clicks": clicks,
        "impressions": impressions,
        "reported_position": f"{reported_position:.4f}",
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class GscPropertyConfig:
    """Domain representation of a configured GSC property."""

    property_code: str
    display_name: str
    site_url: str
    canonical_hosts: tuple[str, ...]
    snapshot_hosts: tuple[str, ...]
    eligible_source_codes: tuple[str, ...]
    search_type: GscSearchType = "web"
    source_kind: GscPropertySourceKind = "gsc_api"


@dataclass(frozen=True, slots=True)
class GscPropertyView:
    """Property overview including latest import metadata."""

    property_code: str
    display_name: str
    site_url: str
    canonical_hosts: tuple[str, ...]
    snapshot_hosts: tuple[str, ...]
    eligible_source_codes: tuple[str, ...]
    search_type: GscSearchType
    source_kind: GscPropertySourceKind
    last_import_status: IngestionStatus | None
    last_import_at: datetime | None
    total_fact_rows: int


@dataclass(frozen=True, slots=True)
class GscReportRowInput:
    """Single parsed row from GSC searchAnalytics.query."""

    report_date: date
    raw_page_url: str
    clicks: int
    impressions: int
    reported_position: Decimal


@dataclass(frozen=True, slots=True)
class NormalizedGscFactInput:
    """Validated and normalized GSC daily page fact ready for persistence."""

    report_date: date
    search_type: GscSearchType
    raw_page_url: str
    normalized_path: str
    clicks: int
    impressions: int
    reported_position: Decimal
    position_impressions_sum: Decimal
    content_hash: str


@dataclass(frozen=True, slots=True)
class GscImportSummary:
    """Result summary of a GSC report import run."""

    run_id: int
    property_code: str
    status: IngestionStatus
    records_total: int
    records_created: int
    records_updated: int
    records_unchanged: int
    records_removed: int
    error_summary: str | None = None


@dataclass(frozen=True, slots=True)
class GscSyncResult:
    """Outcome summary of syncing a live GSC Search Analytics window."""

    property_code: str
    site_url: str
    date_start: date
    date_end: date
    report_definition: str
    rows_fetched: int
    pages_fetched: int
    import_summary: GscImportSummary


@dataclass(frozen=True, slots=True)
class GscImportRunView:
    """Read-model projection of a GSC import run."""

    id: int
    property_code: str
    display_name: str
    report_definition: str
    fixture_name: str
    date_start: date
    date_end: date
    search_type: str
    data_state: str
    status: IngestionStatus
    records_total: int
    records_created: int
    records_updated: int
    records_unchanged: int
    records_removed: int
    quality_metadata: dict[str, object]
    error_summary: str | None
    started_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True, slots=True)
class GscFactRecord:
    """Persisted GSC daily page observation."""

    id: int
    property_code: str
    report_definition: str
    report_date: date
    search_type: str
    raw_page_url: str
    normalized_path: str
    clicks: int
    impressions: int
    reported_position: Decimal
    position_impressions_sum: Decimal
    imported_at: datetime


@dataclass(frozen=True, slots=True)
class GscCatalogCandidate:
    """Eligible source product projection used by the GSC URL resolver."""

    source_product_id: int
    canonical_product_id: int
    canonical_title: str
    source_code: str
    external_id: str
    sku: str | None
    permalink: str | None
    language_code: str | None
    is_active: bool = True


@dataclass(frozen=True, slots=True)
class SourceProductUrlAliasInput:
    """Validated URL alias input for persistence."""

    source_code: str
    source_product_external_id: str
    normalized_path: str
    reference_url: str
    language_code: str
    alias_type: GscAliasType
    provenance: str


@dataclass(frozen=True, slots=True)
class GscUrlAliasRecord:
    """Persisted verified URL alias joined with its target SourceProduct."""

    source_product_id: int
    canonical_product_id: int
    canonical_title: str
    source_code: str
    external_id: str
    sku: str | None
    normalized_path: str
    reference_url: str
    language_code: str
    alias_type: GscAliasType
    provenance: str


@dataclass(frozen=True, slots=True)
class GscUrlResolution:
    """Deterministic explanation of how a GSC page URL resolves against the catalog."""

    classification: GscUrlClassification
    match_kind: GscMatchKind | None
    source_product_id: int | None
    canonical_product_id: int | None
    canonical_title: str | None
    source_code: str | None
    external_id: str | None
    sku: str | None
    language_code: str | None
    provenance: str | None
    rule: str
    explanation: str


def build_gsc_lookup_index(
    *,
    candidates: Sequence[GscCatalogCandidate],
    aliases: Sequence[GscUrlAliasRecord],
    allowed_catalog_hosts: frozenset[str],
) -> tuple[dict[str, list[GscCatalogCandidate]], dict[str, list[GscUrlAliasRecord]]]:
    """Index eligible direct permalinks and verified aliases by normalized path."""
    direct_by_path: dict[str, list[GscCatalogCandidate]] = {}
    for candidate in candidates:
        if not candidate.permalink:
            continue
        norm = normalize_url_for_store(candidate.permalink, allowed_hosts=allowed_catalog_hosts)
        if not norm.host_allowed:
            continue
        direct_by_path.setdefault(norm.normalized_path, []).append(candidate)

    alias_by_path: dict[str, list[GscUrlAliasRecord]] = {}
    for alias in aliases:
        alias_by_path.setdefault(alias.normalized_path, []).append(alias)

    return direct_by_path, alias_by_path


def resolve_gsc_page_url(
    *,
    raw_page_url: str,
    canonical_hosts: frozenset[str],
    direct_by_path: dict[str, list[GscCatalogCandidate]],
    alias_by_path: dict[str, list[GscUrlAliasRecord]],
) -> GscUrlResolution:
    """Deterministically classify and resolve a GSC page URL without fuzzy matching."""
    norm = normalize_url_for_store(raw_page_url, allowed_hosts=canonical_hosts)
    if not norm.host_allowed:
        return GscUrlResolution(
            classification="other_unresolved",
            match_kind=None,
            source_product_id=None,
            canonical_product_id=None,
            canonical_title=None,
            source_code=None,
            external_id=None,
            sku=None,
            language_code=None,
            provenance=None,
            rule="host_not_allowed",
            explanation=f"Host '{norm.host or 'missing'}' is outside property canonical_hosts.",
        )

    direct_matches = direct_by_path.get(norm.normalized_path, [])
    alias_matches = alias_by_path.get(norm.normalized_path, [])

    matched_sp_ids = {m.source_product_id for m in direct_matches} | {
        a.source_product_id for a in alias_matches
    }

    if len(matched_sp_ids) > 1:
        return GscUrlResolution(
            classification="ambiguous",
            match_kind=None,
            source_product_id=None,
            canonical_product_id=None,
            canonical_title=None,
            source_code=None,
            external_id=None,
            sku=None,
            language_code=None,
            provenance=None,
            rule="ambiguous_path_mapping",
            explanation=(
                f"Normalized path '{norm.normalized_path}' resolves to "
                f"{len(matched_sp_ids)} distinct source products."
            ),
        )

    if direct_matches:
        match = direct_matches[0]
        return GscUrlResolution(
            classification="matched_product",
            match_kind="direct_permalink",
            source_product_id=match.source_product_id,
            canonical_product_id=match.canonical_product_id,
            canonical_title=match.canonical_title,
            source_code=match.source_code,
            external_id=match.external_id,
            sku=match.sku,
            language_code=match.language_code,
            provenance="source_products.permalink",
            rule="direct_permalink_path",
            explanation=f"Exact normalized path match to {match.source_code} #{match.external_id}.",
        )

    if alias_matches:
        alias = alias_matches[0]
        return GscUrlResolution(
            classification="matched_product",
            match_kind=alias.alias_type,
            source_product_id=alias.source_product_id,
            canonical_product_id=alias.canonical_product_id,
            canonical_title=alias.canonical_title,
            source_code=alias.source_code,
            external_id=alias.external_id,
            sku=alias.sku,
            language_code=alias.language_code,
            provenance=alias.provenance,
            rule=f"verified_alias:{alias.alias_type}",
            explanation=(
                f"Verified {alias.alias_type} ({alias.language_code}) via {alias.provenance}."
            ),
        )

    path = norm.normalized_path
    if (
        path in _NON_PRODUCT_EXACT_PATHS
        or any(path.startswith(prefix) for prefix in _NON_PRODUCT_PREFIXES)
        or "product-page=" in norm.structural_query
    ):
        return GscUrlResolution(
            classification="recognized_non_product",
            match_kind=None,
            source_product_id=None,
            canonical_product_id=None,
            canonical_title=None,
            source_code=None,
            external_id=None,
            sku=None,
            language_code=None,
            provenance=None,
            rule="non_product_route",
            explanation=f"Path '{path}' matches a recognized non-product route.",
        )

    if is_potential_product_path(path):
        return GscUrlResolution(
            classification="unmatched_potential_product",
            match_kind=None,
            source_product_id=None,
            canonical_product_id=None,
            canonical_title=None,
            source_code=None,
            external_id=None,
            sku=None,
            language_code=None,
            provenance=None,
            rule="unmatched_product_prefix",
            explanation=(
                f"Path '{path}' uses a product route prefix with no catalog or alias match."
            ),
        )

    return GscUrlResolution(
        classification="other_unresolved",
        match_kind=None,
        source_product_id=None,
        canonical_product_id=None,
        canonical_title=None,
        source_code=None,
        external_id=None,
        sku=None,
        language_code=None,
        provenance=None,
        rule="other_unresolved_route",
        explanation=f"Path '{path}' is outside product and recognized non-product patterns.",
    )


def compute_ctr(clicks: int, impressions: int) -> float | None:
    """Compute exact CTR = clicks / impressions, or None when impressions == 0."""
    if impressions <= 0:
        return None
    return clicks / impressions


def compute_weighted_position(position_impressions_sum: Decimal, impressions: int) -> float | None:
    """Compute impression-weighted average position, or None when impressions == 0."""
    if impressions <= 0:
        return None
    return float(position_impressions_sum / Decimal(impressions))


@dataclass(frozen=True, slots=True)
class GscSearchAnalyticsPage:
    """Single paginated response from POST /sites/{siteUrl}/searchAnalytics/query."""

    rows: tuple[GscReportRowInput, ...]
    response_aggregation_type: str | None


class GscSearchAnalyticsClient(Protocol):
    """Port for read-only Google Search Console Search Analytics queries."""

    async def query_search_analytics_page(
        self,
        *,
        site_url: str,
        date_start: date,
        date_end: date,
        dimensions: Sequence[str],
        search_type: GscSearchType,
        data_state: GscDataState,
        aggregation_type: str,
        row_limit: int,
        start_row: int,
    ) -> GscSearchAnalyticsPage:
        """Fetch one paginated slice from searchAnalytics.query."""
        ...


class GscIngestionRepository(Protocol):
    """Persistence port for GSC properties, import runs, daily facts, and URL aliases."""

    async def upsert_property(self, config: GscPropertyConfig) -> GscPropertyConfig:
        """Create or update a GSC property configuration."""
        ...

    async def get_property(self, property_code: str) -> GscPropertyConfig | None:
        """Fetch a configured GSC property by code."""
        ...

    async def record_failed_import(
        self,
        *,
        property_code: str,
        report_definition: str,
        fixture_name: str,
        date_start: date,
        date_end: date,
        search_type: GscSearchType,
        data_state: GscDataState,
        total_records: int,
        quality_metadata: dict[str, object],
        error_summary: str,
    ) -> int:
        """Persist a failed GSC import run audit record."""
        ...

    async def import_facts_snapshot(
        self,
        *,
        property_code: str,
        report_definition: str,
        fixture_name: str,
        date_start: date,
        date_end: date,
        search_type: GscSearchType,
        data_state: GscDataState,
        quality_metadata: dict[str, object],
        facts: Sequence[NormalizedGscFactInput],
        fence: SyncExecutionFence | None = None,
    ) -> GscImportSummary:
        """Atomically replace GSC daily facts for the target window and record provenance."""
        ...

    async def sync_url_aliases(
        self,
        *,
        source_code: str,
        aliases: Sequence[SourceProductUrlAliasInput],
    ) -> tuple[int, int]:
        """Persist verified URL aliases, rejecting any ambiguous path conflicts."""
        ...


class GscQueryRepository(Protocol):
    """Read-only query port for GSC analytics endpoints."""

    async def list_properties(self) -> tuple[GscPropertyView, ...]:
        """List configured GSC properties with latest import status."""
        ...

    async def get_property(self, property_code: str) -> GscPropertyConfig | None:
        """Return property config for property_code, or None."""
        ...

    async def list_facts_for_window(
        self,
        *,
        property_code: str,
        report_definition: str,
        search_type: GscSearchType,
        date_from: date,
        date_to: date,
    ) -> tuple[GscFactRecord, ...]:
        """Return GSC daily page facts within the requested window."""
        ...

    async def list_url_aggregates_for_window(
        self,
        *,
        property_code: str,
        report_definition: str,
        search_type: GscSearchType,
        date_from: date,
        date_to: date,
    ) -> tuple[GscUrlAggregateRow, ...]:
        """Return SQL-aggregated GSC metrics grouped by (raw_page_url, normalized_path)."""
        ...

    async def list_daily_aggregates_for_window(
        self,
        *,
        property_code: str,
        report_definition: str,
        search_type: GscSearchType,
        date_from: date,
        date_to: date,
    ) -> tuple[GscDailyAggregateRow, ...]:
        """Return SQL-aggregated daily GSC totals ordered by report_date ASC."""
        ...

    async def list_eligible_candidates(
        self,
        eligible_source_codes: Sequence[str],
    ) -> tuple[GscCatalogCandidate, ...]:
        """Return eligible source products (including inactive historical products)."""
        ...

    async def list_url_aliases(
        self,
        eligible_source_codes: Sequence[str],
    ) -> tuple[GscUrlAliasRecord, ...]:
        """Return active verified URL aliases for eligible source systems."""
        ...

    async def get_lookup_index(
        self,
        eligible_source_codes: Sequence[str],
        allowed_catalog_hosts: frozenset[str],
    ) -> tuple[dict[str, list[GscCatalogCandidate]], dict[str, list[GscUrlAliasRecord]]]:
        """Return watermark-validated (direct_by_path, alias_by_path) lookup indexes."""
        ...

    async def list_import_runs(
        self,
        *,
        property_code: str | None = None,
        limit: int = 20,
    ) -> tuple[GscImportRunView, ...]:
        """Return recent GSC import runs."""
        ...
