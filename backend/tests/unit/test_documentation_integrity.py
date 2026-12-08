"""Deterministic checks for markdown links, referenced repo paths, routes, and secret hygiene."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
OPENAPI_PATH = REPO_ROOT / "docs" / "api" / "openapi.v1.json"

_MARKDOWN_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
_BACKTICK_REPO_PATH_RE = re.compile(
    r"`((?:backend|frontend|docs/architecture|docs/engineering|docs/adr|docs/testing|docs/api|docs/project-atlas|scripts|\.github)/[A-Za-z0-9_.\-/]+)`"
)
_BACKTICK_LAYER_PY_PATH_RE = re.compile(
    r"`((?:domain|application|infrastructure|api)/[A-Za-z0-9_.\-/]+\.py)`"
)
_BACKTICK_API_ROUTE_RE = re.compile(r"`((?:GET|POST)\s+)?(/api/v1/[A-Za-z0-9_.\-/{}]+)`")
_ALLOWED_API_PREFIXES: frozenset[str] = frozenset({"/api/v1/intelligence/comparisons"})
_PLANNED_OR_RETIRED_PATHS: frozenset[str] = frozenset(
    {
        "domain/orders.py",
        "application/orders_sync.py",
        "application/orders_queries.py",
        # Retired Phase 6.2B module cited in ADR 0007.
        "infrastructure/db/intelligence_repository.py",
    }
)
# Explicitly gitignored build output paths that are legitimately cited in
# architecture/runtime documentation but absent in a clean Git checkout.
_GENERATED_NON_CHECKOUT_PATHS: frozenset[str] = frozenset(
    {
        "frontend/dist",
    }
)

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:ck|cs)_[A-Za-z0-9]{12,}\b"),
    re.compile(r"BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY"),
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
)

# Canonical project documentation targets; intentionally excludes separate docs/ux-redesign/.
DOC_FILES: list[Path] = sorted(
    [
        REPO_ROOT / "AGENTS.md",
        REPO_ROOT / "README.md",
        *(
            [REPO_ROOT / "docs" / "STATUS.md"]
            if (REPO_ROOT / "docs" / "STATUS.md").exists()
            else []
        ),
        *REPO_ROOT.glob("backend/**/AGENTS.md"),
        REPO_ROOT / "frontend" / "AGENTS.md",
        *(REPO_ROOT / ".agents" / "rules").glob("*.md"),
        REPO_ROOT / "docs" / "architecture.md",
        *(REPO_ROOT / "docs" / "architecture").glob("*.md"),
        *(REPO_ROOT / "docs" / "engineering").glob("*.md"),
        *(REPO_ROOT / "docs" / "adr").glob("*.md"),
        *(REPO_ROOT / "docs" / "testing").glob("*.md"),
        *(
            (REPO_ROOT / "docs" / "project-atlas").rglob("*.md")
            if (REPO_ROOT / "docs" / "project-atlas").exists()
            else []
        ),
    ]
)


def _strip_code_fences(text: str) -> str:
    lines: list[str] = []
    in_fence = False
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if not in_fence:
            lines.append(line)
    return "\n".join(lines)


def test_documented_relative_markdown_links_resolve() -> None:
    """Verify every relative link target across architecture, workflow, ADR, and rule docs."""
    assert DOC_FILES, "Expected documentation files to validate."
    broken: list[str] = []
    for doc_path in DOC_FILES:
        rel_doc = doc_path.relative_to(REPO_ROOT)
        prose = _strip_code_fences(doc_path.read_text(encoding="utf-8"))
        for match in _MARKDOWN_LINK_RE.finditer(prose):
            raw_target = match.group(1).strip().split()[0]
            if not raw_target or raw_target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            target_no_anchor = raw_target.split("#", 1)[0]
            if not target_no_anchor:
                continue
            resolved = (doc_path.parent / target_no_anchor).resolve()
            if not resolved.exists():
                broken.append(f"{rel_doc}: broken link target '{raw_target}'")

    assert not broken, "Broken markdown links:\n" + "\n".join(broken)


def _find_missing_backticked_paths(doc_files: Sequence[Path], repo_root: Path) -> list[str]:
    missing: list[str] = []
    for doc_path in doc_files:
        rel_doc = doc_path.relative_to(repo_root)
        prose = _strip_code_fences(doc_path.read_text(encoding="utf-8"))
        for match in _BACKTICK_REPO_PATH_RE.finditer(prose):
            raw_path = match.group(1).rstrip("/.")
            if (
                raw_path in _GENERATED_NON_CHECKOUT_PATHS
                or "*" in raw_path
                or "{" in raw_path
                or "<" in raw_path
            ):
                continue
            candidate = repo_root / raw_path
            if not candidate.exists():
                missing.append(f"{rel_doc}: missing referenced path '{match.group(1)}'")
        for match in _BACKTICK_LAYER_PY_PATH_RE.finditer(prose):
            raw_rel = match.group(1)
            if (
                raw_rel in _PLANNED_OR_RETIRED_PATHS
                or "*" in raw_rel
                or "{" in raw_rel
                or "<" in raw_rel
            ):
                continue
            # Also ignore occurrences embedded inside longer repo-rooted paths (checked above).
            start = match.start(1)
            if start > 0 and prose[start - 1] == "/":
                continue
            candidate = repo_root / "backend" / "src" / "product_intelligence" / raw_rel
            if not candidate.exists():
                missing.append(f"{rel_doc}: missing referenced backend module '{raw_rel}'")
    return missing


def test_backticked_repository_paths_exist() -> None:
    """Verify explicit repo-rooted paths referenced in docs/AGENTS.md resolve to real paths."""
    missing = _find_missing_backticked_paths(DOC_FILES, REPO_ROOT)
    assert not missing, "Non-existent paths referenced in documentation:\n" + "\n".join(missing)


def test_generated_paths_allowed_without_weakening_invalid_path_detection(tmp_path: Path) -> None:
    """Clean checkouts without frontend/dist pass, while invalid repo paths are still caught."""
    doc = tmp_path / "docs" / "architecture" / "sample.md"
    doc.parent.mkdir(parents=True)
    # Generated build output path is absent in tmp_path, yet explicitly allowed.
    doc.write_text(
        "Nginx serves static `frontend/dist` assets built during Docker packaging.\n",
        encoding="utf-8",
    )
    assert not (tmp_path / "frontend" / "dist").exists()
    assert _find_missing_backticked_paths([doc], tmp_path) == []

    # Invalid repository paths must still be reported as missing.
    doc.write_text(
        "Valid generated `frontend/dist`, invalid `frontend/nonexistent.ts` "
        "and `domain/missing.py`.\n",
        encoding="utf-8",
    )
    missing = _find_missing_backticked_paths([doc], tmp_path)
    assert len(missing) == 2
    assert any("frontend/nonexistent.ts" in item for item in missing)
    assert any("domain/missing.py" in item for item in missing)


def test_documented_api_v1_routes_match_openapi_spec() -> None:
    """Verify concrete /api/v1 routes cited in docs match exported docs/api/openapi.v1.json."""
    spec = json.loads(OPENAPI_PATH.read_text(encoding="utf-8"))
    valid_routes: set[str] = set(spec["paths"].keys())
    unknown: list[str] = []

    for doc_path in DOC_FILES:
        rel_doc = doc_path.relative_to(REPO_ROOT)
        prose = _strip_code_fences(doc_path.read_text(encoding="utf-8"))
        for match in _BACKTICK_API_ROUTE_RE.finditer(prose):
            route = match.group(2)
            if "*" in route or "..." in route:
                continue
            is_known = route in valid_routes or route in _ALLOWED_API_PREFIXES
            if not is_known:
                unknown.append(f"{rel_doc}: unknown route '{route}'")

    assert not unknown, "Unknown API routes cited in documentation:\n" + "\n".join(unknown)


def test_documentation_contains_no_accidental_secrets() -> None:
    """Verify markdown documentation contains no live credential or key material."""
    hits: list[str] = []
    for doc_path in DOC_FILES:
        rel_doc = doc_path.relative_to(REPO_ROOT)
        text = doc_path.read_text(encoding="utf-8")
        for pattern in _SECRET_PATTERNS:
            if pattern.search(text):
                hits.append(f"{rel_doc}: matched sensitive pattern {pattern.pattern}")

    assert not hits, "Potential secret material found in documentation:\n" + "\n".join(hits)
