"""Pure domain contracts for source-scoped category hierarchy and catalogue price tax basis."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from product_intelligence.domain.sync import SyncExecutionFence

PriceTaxBasis = Literal[
    "tax_inclusive",
    "tax_exclusive",
    "unspecified",
    "uncertain_pending_reconciliation",
]
VALID_PRICE_TAX_BASES: frozenset[str] = frozenset(
    {
        "tax_inclusive",
        "tax_exclusive",
        "unspecified",
        "uncertain_pending_reconciliation",
    }
)

CategoryHierarchyStatus = Literal[
    "unknown",
    "root",
    "resolved",
    "unresolved_parent",
    "cycle_detected",
    "self_parent",
]


@dataclass(frozen=True, slots=True)
class NormalizedCategoryMetadata:
    """Authoritative source-scoped category metadata acquired from an external catalogue."""

    external_category_id: str
    name: str
    slug: str | None = None
    parent_external_category_id: str | None = None
    is_authoritative_id: bool = True


@dataclass(frozen=True, slots=True)
class CategoryHierarchyInput:
    """Minimal source-scoped category record needed to compute deterministic hierarchy paths."""

    external_category_id: str
    name: str
    parent_external_category_id: str | None
    hierarchy_synced_at: datetime | None


@dataclass(frozen=True, slots=True)
class ResolvedCategoryHierarchy:
    """Deterministic hierarchy resolution result for one category within a single source."""

    external_category_id: str
    parent_external_category_id: str | None
    hierarchy_path: str | None
    hierarchy_status: CategoryHierarchyStatus
    depth: int | None


@dataclass(frozen=True, slots=True)
class SourcePriceTaxBasisMetadata:
    """Verified source-level catalogue price tax basis and provenance."""

    price_tax_basis: PriceTaxBasis = "unspecified"
    price_tax_basis_provenance: str | None = None
    price_tax_basis_verified_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class WooCommerceMetadataSyncReport:
    """Traceable outcome of a metadata-only WooCommerce category & tax-basis acquisition."""

    source_code: str
    dry_run: bool
    sync_categories: bool
    sync_tax_basis: bool
    language_code: str = "es"
    pages_fetched: int = 0
    expected_total: int | None = None
    expected_total_pages: int | None = None
    pagination_complete: bool = False
    categories_fetched: int = 0
    categories_skipped: int = 0
    categories_created: int = 0
    categories_updated: int = 0
    categories_unchanged: int = 0
    root_count: int = 0
    resolved_count: int = 0
    unresolved_parent_category_ids: tuple[str, ...] = ()
    missing_referenced_category_ids: tuple[str, ...] = ()
    self_parent_category_ids: tuple[str, ...] = ()
    cycle_category_ids: tuple[str, ...] = ()
    skip_reasons: dict[str, int] = field(default_factory=dict[str, int])
    price_tax_basis: PriceTaxBasis = "unspecified"
    price_tax_basis_provenance: str | None = None
    tax_basis_updated: bool = False
    tax_basis_preserved_previous: bool = False
    tax_basis_changed_from: PriceTaxBasis | None = None


@dataclass(frozen=True, slots=True)
class PriceTaxBasisUpdateOutcome:
    """Repository outcome of updating or preserving source catalogue price tax basis."""

    changed: bool
    preserved_existing: bool
    previous_basis: PriceTaxBasis
    effective_basis: PriceTaxBasis
    effective_provenance: str | None


@dataclass(frozen=True, slots=True)
class CategoryHierarchyUpsertOutcome:
    """Repository outcome of upserting authoritative source-scoped category metadata."""

    created_count: int
    updated_count: int
    unchanged_count: int
    all_source_categories: tuple[CategoryHierarchyInput, ...]
    referenced_external_category_ids: frozenset[str]


class SourceMetadataRepository(Protocol):
    """Port for source-scoped category hierarchy and catalogue price tax-basis persistence."""

    async def upsert_source_categories_hierarchy(
        self,
        source_code: str,
        categories: Sequence[NormalizedCategoryMetadata],
        *,
        dry_run: bool = False,
        synced_at: datetime | None = None,
        fence: SyncExecutionFence | None = None,
    ) -> CategoryHierarchyUpsertOutcome:
        """Upsert authoritative category hierarchy metadata without deleting existing categories."""
        ...

    async def update_source_price_tax_basis(
        self,
        source_code: str,
        *,
        price_tax_basis: PriceTaxBasis,
        provenance: str | None,
        verified_at: datetime | None,
        dry_run: bool = False,
        allow_verified_flip: bool = False,
        fence: SyncExecutionFence | None = None,
    ) -> PriceTaxBasisUpdateOutcome:
        """Persist verified source-level catalogue price tax basis without touching product runs."""
        ...


def normalize_woocommerce_category(
    raw: Mapping[str, object],
    *,
    expected_language: str | None = None,
) -> tuple[NormalizedCategoryMetadata | None, str | None]:
    """Validate and normalize one WooCommerce REST category record.

    Returns ``(normalized_category, skip_or_reject_reason)``.
    Never infers parent relationships from names, slugs, or URL paths.
    """
    if expected_language is not None:
        raw_lang = raw.get("lang")
        if isinstance(raw_lang, str) and raw_lang.strip():
            detected = raw_lang.strip().lower()
            if detected != expected_language.strip().lower():
                return None, f"non_target_language:{detected}"

    raw_id = raw.get("id")
    if raw_id is None or isinstance(raw_id, bool) or not str(raw_id).strip():
        return None, "missing_external_category_id"
    ext_id = str(raw_id).strip()
    if len(ext_id) > 128:
        return None, "external_category_id_too_long"

    raw_name = raw.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        return None, "missing_name"
    name = raw_name.strip()[:255]

    raw_slug = raw.get("slug")
    slug = raw_slug.strip()[:255] if isinstance(raw_slug, str) and raw_slug.strip() else None

    raw_parent = raw.get("parent")
    parent_ext_id: str | None = None
    if raw_parent is not None and not isinstance(raw_parent, bool):
        parent_str = str(raw_parent).strip()
        if parent_str and parent_str != "0":
            if len(parent_str) > 128:
                return None, "parent_external_category_id_too_long"
            parent_ext_id = parent_str

    return (
        NormalizedCategoryMetadata(
            external_category_id=ext_id,
            name=name,
            slug=slug,
            parent_external_category_id=parent_ext_id,
            is_authoritative_id=True,
        ),
        None,
    )


def resolve_category_hierarchy(
    categories: Sequence[CategoryHierarchyInput],
    *,
    separator: str = " > ",
) -> dict[str, ResolvedCategoryHierarchy]:
    """Resolve deterministic source-scoped category hierarchy paths.

    Callers MUST pass categories from a single ``source_system_id`` only.
    Distinguishes:
    - ``unknown``: category has never had authoritative hierarchy metadata synced.
    - ``root``: confirmed top-level category (``hierarchy_synced_at`` set, ``parent`` is None).
    - ``resolved``: ancestor chain resolves cleanly to a confirmed root.
    - ``unresolved_parent``: parent (or an ancestor) is absent from this source's table.
    - ``self_parent``: category references itself as parent.
    - ``cycle_detected``: ancestor chain forms a cycle (e.g. A -> B -> A).
    """
    by_id: dict[str, CategoryHierarchyInput] = {c.external_category_id: c for c in categories}
    resolved: dict[str, ResolvedCategoryHierarchy] = {}

    for cat in categories:
        ext_id = cat.external_category_id
        if cat.hierarchy_synced_at is None:
            resolved[ext_id] = ResolvedCategoryHierarchy(
                external_category_id=ext_id,
                parent_external_category_id=None,
                hierarchy_path=None,
                hierarchy_status="unknown",
                depth=None,
            )
            continue

        parent_id = cat.parent_external_category_id
        if parent_id is None:
            resolved[ext_id] = ResolvedCategoryHierarchy(
                external_category_id=ext_id,
                parent_external_category_id=None,
                hierarchy_path=cat.name,
                hierarchy_status="root",
                depth=0,
            )
            continue

        if parent_id == ext_id:
            resolved[ext_id] = ResolvedCategoryHierarchy(
                external_category_id=ext_id,
                parent_external_category_id=parent_id,
                hierarchy_path=None,
                hierarchy_status="self_parent",
                depth=None,
            )
            continue

        # Walk ancestors safely with explicit cycle detection
        names_leaf_to_root: list[str] = [cat.name]
        visited: set[str] = {ext_id}
        curr_parent_id: str | None = parent_id
        status: CategoryHierarchyStatus = "resolved"

        while curr_parent_id is not None:
            if curr_parent_id in visited:
                status = "cycle_detected"
                break
            ancestor = by_id.get(curr_parent_id)
            if ancestor is None:
                status = "unresolved_parent"
                break
            visited.add(curr_parent_id)
            names_leaf_to_root.append(ancestor.name)
            if ancestor.hierarchy_synced_at is None:
                # Ancestor exists in table (e.g. from product sync) but its own parent is unknown
                status = "unresolved_parent"
                break
            next_parent = ancestor.parent_external_category_id
            if next_parent == ancestor.external_category_id:
                status = "cycle_detected"
                break
            curr_parent_id = next_parent

        if status == "resolved":
            chain = list(reversed(names_leaf_to_root))
            resolved[ext_id] = ResolvedCategoryHierarchy(
                external_category_id=ext_id,
                parent_external_category_id=parent_id,
                hierarchy_path=separator.join(chain),
                hierarchy_status="resolved",
                depth=len(chain) - 1,
            )
        else:
            resolved[ext_id] = ResolvedCategoryHierarchy(
                external_category_id=ext_id,
                parent_external_category_id=parent_id,
                hierarchy_path=None,
                hierarchy_status=status,
                depth=None,
            )

    return resolved
