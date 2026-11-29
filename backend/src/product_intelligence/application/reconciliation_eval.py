import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from product_intelligence.domain.reconciliation import ProductMatchSnapshot


@dataclass(frozen=True, slots=True)
class EvaluationMetrics:
    """Precision, Recall, and F1 computed against independent ground truth."""

    true_positives: int
    false_positives: int
    false_negatives: int
    precision: float
    recall: float
    f1: float


@dataclass(frozen=True, slots=True)
class ReconciliationEvalReport:
    """Separate evaluation metrics for proposed candidates and confirmed links."""

    ground_truth_pairs: int
    evaluated_sources: tuple[str, ...]
    missing_ground_truth_records: tuple[tuple[str, str], ...]
    proposed_candidates: EvaluationMetrics
    confirmed_links: EvaluationMetrics


def _compute_metrics(
    predicted_pairs: set[frozenset[tuple[str, str]]],
    expected_pairs: set[frozenset[tuple[str, str]]],
) -> EvaluationMetrics:
    tp = len(predicted_pairs & expected_pairs)
    fp = len(predicted_pairs - expected_pairs)
    fn = len(expected_pairs - predicted_pairs)
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    return EvaluationMetrics(
        true_positives=tp,
        false_positives=fp,
        false_negatives=fn,
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1=round(f1, 4),
    )


def evaluate_against_ground_truth(
    ground_truth_path: Path,
    snapshots: Sequence[ProductMatchSnapshot],
    candidate_pairs: Sequence[tuple[int, int]],
    *,
    fixture_paths: Sequence[Path] | None = None,
) -> ReconciliationEvalReport:
    """Compare proposed candidates and confirmed canonical links to scoped ground truth."""
    raw = json.loads(ground_truth_path.read_text(encoding="utf-8"))
    equivalent_pairs = raw.get("equivalent_pairs", [])
    explicit_non_matches = raw.get("explicit_non_matches", [])

    universe_sources: set[str] = set(raw.get("source_codes", []))
    expected_records: set[tuple[str, str]] = set()
    for pair in [*equivalent_pairs, *explicit_non_matches]:
        left_ref = (str(pair["left"]["source_code"]), str(pair["left"]["external_id"]))
        right_ref = (str(pair["right"]["source_code"]), str(pair["right"]["external_id"]))
        universe_sources.add(left_ref[0])
        universe_sources.add(right_ref[0])
        expected_records.add(left_ref)
        expected_records.add(right_ref)

    fixture_universe_keys: set[tuple[str, str]] | None = None
    if fixture_paths:
        fixture_universe_keys = set()
        for fpath in fixture_paths:
            fdata = json.loads(fpath.read_text(encoding="utf-8"))
            src_code = str(fdata["source"]["code"])
            universe_sources.add(src_code)
            for prod in fdata.get("products", []):
                ref = (src_code, str(prod["external_id"]))
                fixture_universe_keys.add(ref)
                expected_records.add(ref)

    expected_pairs: set[frozenset[tuple[str, str]]] = {
        frozenset(
            {
                (str(pair["left"]["source_code"]), str(pair["left"]["external_id"])),
                (str(pair["right"]["source_code"]), str(pair["right"]["external_id"])),
            }
        )
        for pair in equivalent_pairs
    }

    if fixture_universe_keys is not None:
        scoped_snapshots = [
            s for s in snapshots if (s.source_code, s.external_id) in fixture_universe_keys
        ]
    else:
        scoped_snapshots = [s for s in snapshots if s.source_code in universe_sources]
    scoped_keys = {(s.source_code, s.external_id) for s in scoped_snapshots}
    missing_records = tuple(sorted(expected_records - scoped_keys))

    by_id = {s.id: s for s in scoped_snapshots}
    proposed_set: set[frozenset[tuple[str, str]]] = set()
    for left_id, right_id in candidate_pairs:
        left = by_id.get(left_id)
        right = by_id.get(right_id)
        if left is not None and right is not None:
            proposed_set.add(
                frozenset(
                    {
                        (left.source_code, left.external_id),
                        (right.source_code, right.external_id),
                    }
                )
            )

    by_canonical: dict[int, list[ProductMatchSnapshot]] = {}
    for snap in scoped_snapshots:
        by_canonical.setdefault(snap.canonical_product_id, []).append(snap)

    confirmed_set: set[frozenset[tuple[str, str]]] = set()
    for group in by_canonical.values():
        if len(group) < 2:
            continue
        for i, left in enumerate(group):
            for right in group[i + 1 :]:
                if left.source_system_id != right.source_system_id:
                    confirmed_set.add(
                        frozenset(
                            {
                                (left.source_code, left.external_id),
                                (right.source_code, right.external_id),
                            }
                        )
                    )

    return ReconciliationEvalReport(
        ground_truth_pairs=len(expected_pairs),
        evaluated_sources=tuple(sorted(universe_sources)),
        missing_ground_truth_records=missing_records,
        proposed_candidates=_compute_metrics(proposed_set, expected_pairs),
        confirmed_links=_compute_metrics(confirmed_set, expected_pairs),
    )
