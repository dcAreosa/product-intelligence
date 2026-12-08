import math
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol

from product_intelligence.domain.products import IngestionStatus, ProductType

CandidateStatus = Literal["pending", "accepted", "rejected", "superseded"]
DecisionType = Literal["accepted", "rejected", "reassigned"]

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_ALNUM_ASCII_RE = re.compile(r"[a-z0-9]")

# Placeholder and generic non-identifying values rejected during SKU/MPN matching.
_PLACEHOLDER_IDENTIFIER_EXACT: frozenset[str] = frozenset(
    {
        "na",
        "n/a",
        "nd",
        "n/d",
        "none",
        "null",
        "nil",
        "nan",
        "tbd",
        "tba",
        "unknown",
        "unk",
        "sin",
        "sn",
        "s/n",
        "sm",
        "s/m",
        "sin mpn",
        "sin sku",
        "no mpn",
        "no sku",
        "no aplica",
        "no disponible",
        "sin referencia",
        "no ref",
        "generico",
        "generic",
        "genérico",
        "varios",
        "otros",
        "other",
        "default",
        "test",
        "dummy",
        "missing",
        "placeholder",
        "pending",
        "pendiente",
    }
)
_PLACEHOLDER_IDENTIFIER_ALNUM: frozenset[str] = frozenset(
    {
        re.sub(r"[^a-z0-9]", "", token)
        for token in _PLACEHOLDER_IDENTIFIER_EXACT
        if re.sub(r"[^a-z0-9]", "", token)
    }
)


def is_valid_gtin(value: str | None) -> bool:
    """Return True when ``value`` is a well-formed non-zero GS1 GTIN (8/12/13/14 digits)."""
    if value is None:
        return False
    cleaned = value.strip()
    if len(cleaned) not in (8, 12, 13, 14):
        return False
    if not (cleaned.isascii() and cleaned.isdigit()):
        return False
    return cleaned.strip("0") != ""


def normalize_valid_gtin(value: str | None) -> str | None:
    """Return stripped valid GTIN, or None for blank/malformed/zero placeholders."""
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned if is_valid_gtin(cleaned) else None


def is_valid_mpn_or_sku(value: str | None) -> bool:
    """Return True when ``value`` is a plausible, non-placeholder SKU or MPN."""
    if value is None:
        return False
    cleaned = " ".join(value.strip().split())
    if len(cleaned) < 2:
        return False
    lowered = cleaned.lower()
    if _ALNUM_ASCII_RE.search(lowered) is None:
        return False
    if cleaned.strip("0") == "":
        return False
    if lowered in _PLACEHOLDER_IDENTIFIER_EXACT:
        return False
    alnum_only = re.sub(r"[^a-z0-9]", "", lowered)
    return not (alnum_only in _PLACEHOLDER_IDENTIFIER_ALNUM or alnum_only.strip("0") == "")


def normalize_valid_mpn(value: str | None) -> str | None:
    """Return stripped valid MPN, or None for placeholders/malformed tokens."""
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned if is_valid_mpn_or_sku(cleaned) else None


def normalize_valid_sku(value: str | None) -> str | None:
    """Return stripped valid SKU, or None for placeholders/malformed tokens."""
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned if is_valid_mpn_or_sku(cleaned) else None


def tokenize_title(title: str) -> frozenset[str]:
    """Normalize a product title into a lowercase alphanumeric token set."""
    return frozenset(_TOKEN_RE.findall(title.lower()))


def jaccard_similarity(left_tokens: frozenset[str], right_tokens: frozenset[str]) -> float:
    """Compute Jaccard similarity between two token sets."""
    if not left_tokens or not right_tokens:
        return 0.0
    union = left_tokens | right_tokens
    return len(left_tokens & right_tokens) / len(union)


@dataclass(frozen=True, slots=True)
class ProductMatchSnapshot:
    """Normalized source product attributes used for deterministic matching."""

    id: int
    source_system_id: int
    source_code: str
    canonical_product_id: int
    external_id: str
    sku: str | None
    gtin: str | None
    mpn: str | None
    product_type: ProductType
    variant_attributes: dict[str, str] | None
    title: str
    category_name: str | None


@dataclass(frozen=True, slots=True)
class MatchEvaluation:
    """Explainable result of a deterministic matching rule."""

    rule_name: str
    confidence_score: Decimal
    evidence: dict[str, object]


type _MpnMultiplicityKey = tuple[int, str, tuple[tuple[str, str], ...] | None]


def _variant_key(
    variant_attributes: dict[str, str] | None,
) -> tuple[tuple[str, str], ...] | None:
    if variant_attributes is None:
        return None
    return tuple(sorted(variant_attributes.items()))


def _compute_non_unique_mpn_keys(
    snapshots: Sequence[ProductMatchSnapshot],
) -> frozenset[_MpnMultiplicityKey]:
    """Identify (source_system_id, mpn_lower, variant_key) shared within one source."""
    counts: Counter[_MpnMultiplicityKey] = Counter()
    for snap in snapshots:
        valid_mpn = normalize_valid_mpn(snap.mpn)
        if valid_mpn is None:
            continue
        key: _MpnMultiplicityKey = (
            snap.source_system_id,
            valid_mpn.lower(),
            _variant_key(snap.variant_attributes),
        )
        counts[key] += 1
    return frozenset(key for key, count in counts.items() if count > 1)


def _has_variant_conflict(left: ProductMatchSnapshot, right: ProductMatchSnapshot) -> bool:
    if (left.product_type == "variable") != (right.product_type == "variable"):
        return True
    if (
        left.variant_attributes is not None
        and right.variant_attributes is not None
        and left.variant_attributes != right.variant_attributes
    ):
        return True
    return (left.variant_attributes is None) != (right.variant_attributes is None) and (
        left.product_type == "variation" or right.product_type == "variation"
    )


def evaluate_product_pair(
    left: ProductMatchSnapshot,
    right: ProductMatchSnapshot,
    *,
    non_unique_mpn_keys: frozenset[_MpnMultiplicityKey] = frozenset(),
) -> MatchEvaluation | None:
    """Evaluate two cross-source products using deterministic, explainable rules."""
    return _evaluate_product_pair_with_tokens(
        left,
        right,
        tokenize_title(left.title),
        tokenize_title(right.title),
        non_unique_mpn_keys=non_unique_mpn_keys,
    )


def _evaluate_product_pair_with_tokens(
    left: ProductMatchSnapshot,
    right: ProductMatchSnapshot,
    left_tokens: frozenset[str],
    right_tokens: frozenset[str],
    *,
    non_unique_mpn_keys: frozenset[_MpnMultiplicityKey] = frozenset(),
) -> MatchEvaluation | None:
    """Evaluate two cross-source products using pre-tokenized titles."""
    if left.source_system_id == right.source_system_id:
        return None

    if _has_variant_conflict(left, right):
        return None

    left_gtin = normalize_valid_gtin(left.gtin)
    right_gtin = normalize_valid_gtin(right.gtin)
    if left_gtin and right_gtin and left_gtin != right_gtin:
        return None

    title_sim = round(jaccard_similarity(left_tokens, right_tokens), 3)

    if left_gtin and right_gtin and left_gtin == right_gtin:
        return MatchEvaluation(
            rule_name="exact_gtin",
            confidence_score=Decimal("0.980"),
            evidence={
                "matched_on": ["gtin"],
                "gtin": left_gtin,
                "title_similarity": title_sim,
                "variant_attributes": left.variant_attributes,
            },
        )

    left_mpn = normalize_valid_mpn(left.mpn)
    right_mpn = normalize_valid_mpn(right.mpn)
    if (
        left_mpn
        and right_mpn
        and left_mpn.lower() == right_mpn.lower()
        and left.variant_attributes == right.variant_attributes
    ):
        vkey = _variant_key(left.variant_attributes)
        left_key: _MpnMultiplicityKey = (left.source_system_id, left_mpn.lower(), vkey)
        right_key: _MpnMultiplicityKey = (right.source_system_id, right_mpn.lower(), vkey)
        if left_key not in non_unique_mpn_keys and right_key not in non_unique_mpn_keys:
            return MatchEvaluation(
                rule_name="exact_mpn_and_variant",
                confidence_score=Decimal("0.930"),
                evidence={
                    "matched_on": ["mpn", "variant_attributes"],
                    "mpn": left_mpn,
                    "title_similarity": title_sim,
                    "variant_attributes": left.variant_attributes,
                },
            )

    left_sku = normalize_valid_sku(left.sku)
    right_sku = normalize_valid_sku(right.sku)
    if left_sku and right_sku and left_sku.lower() == right_sku.lower() and title_sim >= 0.60:
        return MatchEvaluation(
            rule_name="exact_sku_and_normalized_title",
            confidence_score=Decimal("0.880"),
            evidence={
                "matched_on": ["sku", "normalized_title"],
                "sku": left_sku,
                "title_similarity": title_sim,
                "variant_attributes": left.variant_attributes,
            },
        )

    same_category = (
        left.category_name is None
        or right.category_name is None
        or left.category_name.lower() == right.category_name.lower()
    )
    if title_sim >= 0.85 and same_category and left.variant_attributes == right.variant_attributes:
        return MatchEvaluation(
            rule_name="normalized_title_and_category",
            confidence_score=Decimal("0.780"),
            evidence={
                "matched_on": ["normalized_title", "category", "variant_attributes"],
                "title_similarity": title_sim,
                "category_name": left.category_name or right.category_name,
                "variant_attributes": left.variant_attributes,
            },
        )

    return None


def validate_canonical_group_merge(
    left_group: Sequence[ProductMatchSnapshot],
    right_group: Sequence[ProductMatchSnapshot],
    rejected_pairs: set[frozenset[int]],
) -> str | None:
    """Validate that merging two canonical groups preserves cluster-level invariants.

    Returns a deterministic conflict reason string if the merge is unsafe, or None.
    """
    for a in left_group:
        for b in right_group:
            if frozenset({a.id, b.id}) in rejected_pairs:
                return (
                    "Merge blocked: an explicitly rejected relationship exists "
                    "between members of the two canonical groups."
                )
            if a.source_system_id == b.source_system_id and a.id != b.id:
                return (
                    "Merge blocked: distinct listings from the same source system "
                    "cannot share a canonical product."
                )
            if _has_variant_conflict(a, b):
                return (
                    "Merge blocked: incompatible product types or conflicting "
                    "variant attributes across canonical groups."
                )
            a_gtin = normalize_valid_gtin(a.gtin)
            b_gtin = normalize_valid_gtin(b.gtin)
            if a_gtin and b_gtin and a_gtin != b_gtin:
                return "Merge blocked: conflicting authoritative GTINs across canonical groups."
            a_mpn = normalize_valid_mpn(a.mpn)
            b_mpn = normalize_valid_mpn(b.mpn)
            if a_mpn and b_mpn and a_mpn.lower() != b_mpn.lower():
                return (
                    "Merge blocked: conflicting manufacturer part numbers (MPN) "
                    "across canonical groups."
                )
    return None


@dataclass(frozen=True, slots=True)
class CandidateProposal:
    """A candidate pair and evaluation ready for persistence."""

    left_source_product_id: int
    right_source_product_id: int
    evaluation: MatchEvaluation


@dataclass(frozen=True, slots=True)
class MatchCandidateView:
    """Read-model projection of a match candidate with both source products."""

    id: int
    status: CandidateStatus
    rule_name: str
    confidence_score: Decimal
    evidence: dict[str, object]
    left_id: int
    left_source_code: str
    left_external_id: str
    left_sku: str | None
    left_title: str
    left_canonical_id: int
    right_id: int
    right_source_code: str
    right_external_id: str
    right_sku: str | None
    right_title: str
    right_canonical_id: int
    updated_at: datetime
    left_primary_thumbnail_url: str | None = None
    right_primary_thumbnail_url: str | None = None


@dataclass(frozen=True, slots=True)
class ReconciliationSummary:
    """Aggregate counts of reconciliation candidates and canonical links."""

    total_source_products: int
    total_canonical_products: int
    pending_candidates: int
    accepted_candidates: int
    rejected_candidates: int
    superseded_candidates: int


@dataclass(frozen=True, slots=True)
class CandidateGenerationReport:
    """Result of running deterministic candidate generation."""

    evaluated_pairs: int
    created_candidates: int
    updated_candidates: int
    preserved_decisions: int
    superseded_candidates: int = 0


def parse_source_pair(raw: str) -> tuple[str, str] | None:
    """Parse an unordered source pair expression like ``left:right``."""
    for sep in ("<->", ":", ","):
        if sep in raw:
            parts = [part.strip() for part in raw.split(sep)]
            if len(parts) == 2 and parts[0] and parts[1]:
                return parts[0], parts[1]
            return None
    return None


@dataclass(frozen=True, slots=True)
class CandidateFilterQuery:
    """SQL-pushdown filter and pagination criteria for listing match candidates."""

    status: CandidateStatus | None = None
    left_source_code: str | None = None
    right_source_code: str | None = None
    source_pair: str | None = None
    rule_name: str | None = None
    min_confidence: Decimal | None = None
    max_confidence: Decimal | None = None
    search_query: str | None = None
    limit: int = 50
    offset: int = 0
    allowed_source_codes: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class MatchCandidatePage:
    """Paginated match candidate query result with exact filtered count."""

    items: tuple[MatchCandidateView, ...]
    total: int
    limit: int
    offset: int


@dataclass(frozen=True, slots=True)
class DecisionOutcome:
    """Result of accepting, rejecting, or splitting a canonical association."""

    decision: DecisionType
    candidate_id: int | None
    source_product_id: int | None
    target_canonical_product_id: int | None
    previous_canonical_product_id: int | None


@dataclass(frozen=True, slots=True)
class ReconciliationDecisionView:
    """Read-only audit record for a persisted reconciliation decision."""

    id: int
    decision: DecisionType
    decided_by: str
    decided_at: datetime
    reason: str | None
    candidate_id: int | None
    candidate_rule_name: str | None
    candidate_status: CandidateStatus | None
    source_product_id: int | None
    source_code: str | None
    source_external_id: str | None
    source_sku: str | None
    source_title: str | None
    affected_source_codes: tuple[str, ...]
    target_canonical_product_id: int | None
    previous_canonical_product_id: int | None


@dataclass(frozen=True, slots=True)
class ReconciliationDecisionFilterQuery:
    """Filter and pagination parameters for read-only reconciliation decision history."""

    decision: DecisionType | None = None
    source_code: str | None = None
    limit: int = 50
    offset: int = 0
    allowed_source_codes: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class ReconciliationDecisionPage:
    """Paginated reconciliation decision audit history."""

    items: tuple[ReconciliationDecisionView, ...]
    total: int
    limit: int
    offset: int


@dataclass(frozen=True, slots=True)
class IngestionRunView:
    """Read-model projection of an ingestion run."""

    id: int
    source_code: str
    source_name: str
    fixture_name: str
    status: IngestionStatus
    records_total: int
    records_created: int
    records_updated: int
    records_unchanged: int
    records_rejected: int
    error_summary: str | None
    started_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True, slots=True)
class SourceOverviewView:
    """Read-model projection of a source system with product and run counts."""

    code: str
    name: str
    source_type: str
    product_count: int
    run_count: int
    last_run_status: IngestionStatus | None
    last_run_at: datetime | None


class ReconciliationNotFoundError(LookupError):
    """Raised when a candidate or source product ID does not exist."""


class ReconciliationConflictError(ValueError):
    """Raised when a requested decision violates state invariants."""


class ReconciliationRepository(Protocol):
    """Port for persisting and resolving match candidates and decisions."""

    async def list_product_snapshots(self) -> Sequence[ProductMatchSnapshot]:
        """Load all source product snapshots ordered deterministically by id."""
        ...

    async def upsert_candidates(
        self,
        proposals: Sequence[CandidateProposal],
        *,
        dry_run: bool = False,
    ) -> CandidateGenerationReport:
        """Persist new pending candidates while preserving existing decisions."""
        ...

    async def accept_candidate(
        self,
        candidate_id: int,
        *,
        decided_by: str,
        reason: str | None = None,
    ) -> DecisionOutcome:
        """Accept a candidate and merge its source products onto one canonical ID."""
        ...

    async def reject_candidate(
        self,
        candidate_id: int,
        *,
        decided_by: str,
        reason: str | None = None,
    ) -> DecisionOutcome:
        """Reject a candidate and record the decision."""
        ...

    async def split_product(
        self,
        source_product_id: int,
        *,
        decided_by: str,
        reason: str | None = None,
    ) -> DecisionOutcome:
        """Assign a source product to a fresh canonical product without deleting it."""
        ...


class ObservabilityQueryRepository(Protocol):
    """Read-only port for ingestion runs, sources overview, and reconciliation UI."""

    async def list_ingestion_runs(
        self,
        *,
        limit: int = 25,
        allowed_source_codes: Sequence[str] | None = None,
    ) -> Sequence[IngestionRunView]:
        """Return recent ingestion runs ordered newest first."""
        ...

    async def list_sources_overview(
        self,
        *,
        allowed_source_codes: Sequence[str] | None = None,
    ) -> Sequence[SourceOverviewView]:
        """Return all registered source systems with product and run summaries."""
        ...

    async def list_candidates(
        self,
        *,
        status: CandidateStatus | None = None,
        limit: int = 50,
    ) -> Sequence[MatchCandidateView]:
        """Return match candidates with both source product details."""
        ...

    async def list_candidates_page(
        self,
        query: CandidateFilterQuery,
    ) -> MatchCandidatePage:
        """Return paginated, SQL-filtered match candidates and total match count."""
        ...

    async def get_reconciliation_summary(
        self,
        *,
        allowed_source_codes: Sequence[str] | None = None,
    ) -> ReconciliationSummary:
        """Return aggregate reconciliation and canonical link counts."""
        ...

    async def list_decisions_page(
        self,
        query: ReconciliationDecisionFilterQuery,
    ) -> ReconciliationDecisionPage:
        """Return paginated reconciliation decisions authorized across all affected sources."""
        ...


_TITLE_JACCARD_THRESHOLD = 0.85


def generate_candidate_proposals_bruteforce(
    snapshots: Sequence[ProductMatchSnapshot],
) -> tuple[list[CandidateProposal], int]:
    """Reference all-pairs O(N^2) candidate generation for equivalence testing."""
    ordered = sorted(snapshots, key=lambda s: s.id)
    non_unique_mpn_keys = _compute_non_unique_mpn_keys(ordered)
    proposals: list[CandidateProposal] = []
    evaluated_pairs = 0
    for i, left in enumerate(ordered):
        for right in ordered[i + 1 :]:
            if left.source_system_id == right.source_system_id:
                continue
            evaluated_pairs += 1
            evaluation = evaluate_product_pair(
                left,
                right,
                non_unique_mpn_keys=non_unique_mpn_keys,
            )
            if evaluation is not None:
                proposals.append(
                    CandidateProposal(
                        left_source_product_id=left.id,
                        right_source_product_id=right.id,
                        evaluation=evaluation,
                    )
                )
    return proposals, evaluated_pairs


def _add_bucket_pairs(
    buckets: dict[str, list[int]],
    ordered: Sequence[ProductMatchSnapshot],
    candidate_pairs: set[tuple[int, int]],
) -> None:
    for indices in buckets.values():
        if len(indices) < 2:
            continue
        for pos_a, idx_a in enumerate(indices):
            src_a = ordered[idx_a].source_system_id
            for idx_b in indices[pos_a + 1 :]:
                if src_a != ordered[idx_b].source_system_id:
                    candidate_pairs.add((idx_a, idx_b) if idx_a < idx_b else (idx_b, idx_a))


def generate_candidate_proposals(
    snapshots: Sequence[ProductMatchSnapshot],
) -> tuple[list[CandidateProposal], int]:
    """Lossless blocked candidate generation using exact keys and prefix-filtered title tokens.

    Blocks on:
    1. Exact ``gtin`` (for ``exact_gtin``).
    2. Exact case-insensitive ``mpn`` (for ``exact_mpn_and_variant``).
    3. Exact case-insensitive ``sku`` (for ``exact_sku_and_normalized_title``).
    4. Exact prefix-filter over rarest title tokens (threshold >= 0.85,
       guaranteeing zero false negatives for ``normalized_title_and_category``).
    """
    ordered = sorted(snapshots, key=lambda s: s.id)
    if len(ordered) < 2:
        return [], 0

    non_unique_mpn_keys = _compute_non_unique_mpn_keys(ordered)
    gtin_buckets: dict[str, list[int]] = defaultdict(list)
    mpn_buckets: dict[str, list[int]] = defaultdict(list)
    sku_buckets: dict[str, list[int]] = defaultdict(list)
    tokens_by_idx: list[frozenset[str]] = []
    token_freq: Counter[str] = Counter()

    for idx, snap in enumerate(ordered):
        valid_gtin = normalize_valid_gtin(snap.gtin)
        if valid_gtin:
            gtin_buckets[valid_gtin].append(idx)
        valid_mpn = normalize_valid_mpn(snap.mpn)
        if valid_mpn:
            mpn_key: _MpnMultiplicityKey = (
                snap.source_system_id,
                valid_mpn.lower(),
                _variant_key(snap.variant_attributes),
            )
            if mpn_key not in non_unique_mpn_keys:
                mpn_buckets[valid_mpn.lower()].append(idx)
        valid_sku = normalize_valid_sku(snap.sku)
        if valid_sku:
            sku_buckets[valid_sku.lower()].append(idx)
        tokens = tokenize_title(snap.title)
        tokens_by_idx.append(tokens)
        token_freq.update(tokens)

    candidate_pairs: set[tuple[int, int]] = set()
    _add_bucket_pairs(gtin_buckets, ordered, candidate_pairs)
    _add_bucket_pairs(mpn_buckets, ordered, candidate_pairs)
    _add_bucket_pairs(sku_buckets, ordered, candidate_pairs)

    # Exact prefix-filter inverted index for Jaccard >= 0.85
    prefix_buckets: dict[str, list[int]] = defaultdict(list)
    for idx, tokens in enumerate(tokens_by_idx):
        n = len(tokens)
        if n == 0:
            continue
        sorted_tokens = sorted(tokens, key=lambda tok: (token_freq[tok], tok))
        prefix_len = n - math.ceil(_TITLE_JACCARD_THRESHOLD * n) + 1
        for tok in sorted_tokens[:prefix_len]:
            prefix_buckets[tok].append(idx)

    _add_bucket_pairs(prefix_buckets, ordered, candidate_pairs)

    proposals: list[CandidateProposal] = []
    evaluated_pairs = 0
    for idx_a, idx_b in sorted(candidate_pairs):
        evaluated_pairs += 1
        left = ordered[idx_a]
        right = ordered[idx_b]
        evaluation = _evaluate_product_pair_with_tokens(
            left,
            right,
            tokens_by_idx[idx_a],
            tokens_by_idx[idx_b],
            non_unique_mpn_keys=non_unique_mpn_keys,
        )
        if evaluation is not None:
            proposals.append(
                CandidateProposal(
                    left_source_product_id=left.id,
                    right_source_product_id=right.id,
                    evaluation=evaluation,
                )
            )

    return proposals, evaluated_pairs
