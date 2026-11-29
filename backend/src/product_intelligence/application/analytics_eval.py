import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from product_intelligence.domain.analytics import (
    AnalyticsPropertyConfig,
    CatalogAttributionCandidate,
    Ga4FactRecord,
    normalize_ga4_item_variant,
    resolve_ga4_item_identity,
)


@dataclass(frozen=True, slots=True)
class AnalyticsEvalReport:
    """Attribution accuracy and coverage metrics against independent ground truth."""

    evaluated_identities: int
    missing_identities: tuple[tuple[str, str, str], ...]
    true_positives: int
    false_positives: int
    false_negatives: int
    precision: float
    recall: float
    f1: float
    total_fact_rows: int
    matched_fact_rows: int
    unmatched_fact_rows: int
    ambiguous_fact_rows: int
    invalid_fact_rows: int
    observation_row_coverage: float | None
    item_view_weighted_coverage: float | None


def evaluate_analytics_attribution(
    *,
    ground_truth_path: Path,
    properties: Sequence[AnalyticsPropertyConfig],
    facts: Sequence[Ga4FactRecord],
    catalog_candidates: Sequence[CatalogAttributionCandidate],
) -> AnalyticsEvalReport:
    """Evaluate GA4 attribution accuracy within the explicit ground-truth identity universe."""
    raw = json.loads(ground_truth_path.read_text(encoding="utf-8"))
    entries = raw.get("identities", [])

    prop_by_code = {p.property_code: p for p in properties}
    candidates_by_source: dict[str, list[CatalogAttributionCandidate]] = {}
    for cand in catalog_candidates:
        candidates_by_source.setdefault(cand.source_code, []).append(cand)

    universe_keys: set[tuple[str, str, str]] = set()
    expected_by_key: dict[tuple[str, str, str], dict[str, object]] = {}
    for entry in entries:
        pcode = str(entry["property_code"])
        iid = str(entry["item_id"])
        norm_var = normalize_ga4_item_variant(entry.get("item_variant"))
        key = (pcode, iid, norm_var)
        universe_keys.add(key)
        expected_by_key[key] = entry

    scoped_facts = [
        f for f in facts if (f.property_code, f.item_id, f.normalized_item_variant) in universe_keys
    ]
    present_keys = {(f.property_code, f.item_id, f.normalized_item_variant) for f in scoped_facts}
    missing_identities = tuple(sorted(universe_keys - present_keys))

    tp = 0
    fp = 0
    fn = 0

    resolved_by_key: dict[tuple[str, str, str], str] = {}
    for key in sorted(universe_keys):
        pcode, iid, norm_var = key
        prop = prop_by_code.get(pcode)
        if prop is None:
            resolved_by_key[key] = "unmatched"
            if expected_by_key[key]["expected_status"] == "matched":
                fn += 1
            continue

        eligible: list[CatalogAttributionCandidate] = []
        for sc in prop.eligible_source_codes:
            eligible.extend(candidates_by_source.get(sc, ()))

        res = resolve_ga4_item_identity(
            item_id=iid,
            item_variant=norm_var if norm_var else None,
            strategy=prop.item_id_strategy,
            eligible_candidates=eligible,
        )
        resolved_by_key[key] = res.status

        expected_entry = expected_by_key[key]
        exp_status = str(expected_entry["expected_status"])
        exp_src = expected_entry.get("expected_source_code")
        exp_ext = expected_entry.get("expected_external_id")

        if exp_status == "matched":
            if (
                res.status == "matched"
                and res.source_code == exp_src
                and res.external_id == exp_ext
            ):
                tp += 1
            elif res.status == "matched":
                # Wrong source product counts as both FP and FN
                fp += 1
                fn += 1
            else:
                fn += 1
        else:
            if res.status == "matched":
                fp += 1

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

    total_rows = len(scoped_facts)
    matched_rows = 0
    unmatched_rows = 0
    ambiguous_rows = 0
    invalid_rows = 0
    total_views = 0
    matched_views = 0

    for f in scoped_facts:
        total_views += f.items_viewed
        st = resolved_by_key.get(
            (f.property_code, f.item_id, f.normalized_item_variant), "unmatched"
        )
        if st == "matched":
            matched_rows += 1
            matched_views += f.items_viewed
        elif st == "unmatched":
            unmatched_rows += 1
        elif st == "ambiguous":
            ambiguous_rows += 1
        else:
            invalid_rows += 1

    row_cov = round(matched_rows / total_rows, 4) if total_rows > 0 else None
    view_cov = round(matched_views / total_views, 4) if total_views > 0 else None

    return AnalyticsEvalReport(
        evaluated_identities=len(universe_keys),
        missing_identities=missing_identities,
        true_positives=tp,
        false_positives=fp,
        false_negatives=fn,
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1=round(f1, 4),
        total_fact_rows=total_rows,
        matched_fact_rows=matched_rows,
        unmatched_fact_rows=unmatched_rows,
        ambiguous_fact_rows=ambiguous_rows,
        invalid_fact_rows=invalid_rows,
        observation_row_coverage=row_cov,
        item_view_weighted_coverage=view_cov,
    )
