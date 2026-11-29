"""Repository-wide executable architectural fitness checks (AST boundaries & invariants)."""

from __future__ import annotations

import ast
from pathlib import Path

from pydantic import BaseModel

from product_intelligence.application import ai_tool_registry
from product_intelligence.domain.ai_analyst import ALLOWED_AI_TOOLS
from product_intelligence.domain.comparison import METRIC_REGISTRY, METRIC_REGISTRY_BY_ID
from product_intelligence.domain.policies import (
    DEFAULT_MAX_COHORT_DAYS,
    DEFAULT_MAX_COMPARISON_DAYS,
    DEFAULT_MAX_OVERVIEW_DAYS,
)

SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "product_intelligence"

DOMAIN_FORBIDDEN_ROOTS: frozenset[str] = frozenset(
    {
        "alembic",
        "anthropic",
        "fastapi",
        "httpx",
        "openai",
        "psycopg",
        "pydantic",
        "pydantic_settings",
        "sqlalchemy",
        "starlette",
        "uvicorn",
    }
)

APPLICATION_FORBIDDEN_ROOTS: frozenset[str] = frozenset(
    {
        "alembic",
        "anthropic",
        "fastapi",
        "httpx",
        "openai",
        "psycopg",
        "pydantic_settings",
        "sqlalchemy",
        "starlette",
        "uvicorn",
    }
)


def _iter_imported_modules(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    return imported


def _iter_dynamic_import_calls(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    calls: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "__import__":
                calls.append("__import__()")
            elif (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "import_module"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "importlib"
            ):
                calls.append("importlib.import_module()")
    return calls


def test_every_domain_module_is_isolated_from_outer_layers_and_frameworks() -> None:
    """Enforce `domain` never imports `application`, `infrastructure`, `api`, or frameworks."""
    domain_files = sorted((SRC_ROOT / "domain").rglob("*.py"))
    assert domain_files, "Expected domain modules to inspect."

    violations: list[str] = []
    for path in domain_files:
        for module_name in _iter_imported_modules(path):
            root = module_name.split(".", 1)[0]
            if root in DOMAIN_FORBIDDEN_ROOTS:
                violations.append(f"{path.name}: forbidden dependency '{module_name}'")
            if module_name.startswith("product_intelligence."):
                parts = module_name.split(".")
                if len(parts) > 1 and parts[1] in {"application", "infrastructure", "api"}:
                    violations.append(f"{path.name}: forbidden layer import '{module_name}'")
        for call_desc in _iter_dynamic_import_calls(path):
            violations.append(f"{path.name}: forbidden dynamic import '{call_desc}'")

    assert not violations, "Domain layer boundary violations:\n" + "\n".join(violations)


def test_every_application_module_is_isolated_from_infrastructure_and_api() -> None:
    """Enforce `application` never imports `infrastructure`, `api`, FastAPI, or SQLAlchemy."""
    app_files = sorted((SRC_ROOT / "application").rglob("*.py"))
    assert app_files, "Expected application modules to inspect."

    violations: list[str] = []
    for path in app_files:
        for module_name in _iter_imported_modules(path):
            root = module_name.split(".", 1)[0]
            if root in APPLICATION_FORBIDDEN_ROOTS:
                violations.append(f"{path.name}: forbidden dependency '{module_name}'")
            if module_name.startswith("product_intelligence."):
                parts = module_name.split(".")
                if len(parts) > 1 and parts[1] in {"infrastructure", "api"}:
                    violations.append(f"{path.name}: forbidden layer import '{module_name}'")

        for call_desc in _iter_dynamic_import_calls(path):
            violations.append(f"{path.name}: forbidden dynamic import '{call_desc}'")

    assert not violations, "Application layer boundary violations:\n" + "\n".join(violations)


def test_infrastructure_never_imports_api_layer() -> None:
    """Enforce reverse dependency direction: `infrastructure` never imports `api` or FastAPI."""
    infra_files = sorted((SRC_ROOT / "infrastructure").rglob("*.py"))
    assert infra_files, "Expected infrastructure modules to inspect."

    violations: list[str] = []
    for path in infra_files:
        for module_name in _iter_imported_modules(path):
            root = module_name.split(".", 1)[0]
            if root in {"fastapi", "starlette"}:
                violations.append(f"{path.name}: forbidden HTTP framework '{module_name}'")
            if module_name.startswith("product_intelligence."):
                parts = module_name.split(".")
                if len(parts) > 1 and parts[1] == "api":
                    violations.append(f"{path.name}: forbidden reverse import '{module_name}'")

    assert not violations, "Infrastructure layer violations:\n" + "\n".join(violations)


def test_api_routers_stay_thin_without_direct_infra_or_sqlalchemy() -> None:
    """Enforce `api` modules outside `dependencies.py` exclude SQLAlchemy and infrastructure."""
    api_files = sorted((SRC_ROOT / "api").rglob("*.py"))
    assert api_files, "Expected api modules to inspect."

    violations: list[str] = []
    for path in api_files:
        if path.name == "dependencies.py":
            continue
        for module_name in _iter_imported_modules(path):
            root = module_name.split(".", 1)[0]
            if root in {"sqlalchemy", "alembic", "psycopg", "httpx"}:
                violations.append(f"{path.name}: forbidden infra dependency '{module_name}'")
            if module_name.startswith("product_intelligence."):
                parts = module_name.split(".")
                if len(parts) > 1 and parts[1] == "infrastructure":
                    violations.append(f"{path.name}: direct infrastructure import '{module_name}'")
        for call_desc in _iter_dynamic_import_calls(path):
            violations.append(f"{path.name}: forbidden dynamic import '{call_desc}'")

    assert not violations, "API router boundary violations:\n" + "\n".join(violations)


def test_metric_registry_integrity_and_ratio_weight_references() -> None:
    """Ensure METRIC_REGISTRY has unique IDs and valid numerator/denominator/weight refs."""
    ids = [entry.metric_id for entry in METRIC_REGISTRY]
    assert len(ids) == len(set(ids)), "Duplicate metric_id in METRIC_REGISTRY"

    for entry in METRIC_REGISTRY:
        if entry.aggregation_kind == "ratio":
            assert entry.numerator_metric_id in METRIC_REGISTRY_BY_ID
            assert entry.denominator_metric_id in METRIC_REGISTRY_BY_ID
        if entry.aggregation_kind == "weighted_average":
            assert entry.weight_metric_id in METRIC_REGISTRY_BY_ID


def test_ai_tool_argument_models_forbid_extra_fields_and_match_allowlist() -> None:
    """Verify all AI tool Pydantic schemas forbid unknown fields and stay pinned to 7 tools."""
    assert len(ALLOWED_AI_TOOLS) == 7
    tool_arg_models = [
        obj
        for obj in vars(ai_tool_registry).values()
        if (
            isinstance(obj, type)
            and issubclass(obj, BaseModel)
            and obj.__name__.endswith("Args")
            and not obj.__name__.startswith("_")
        )
    ]
    assert len(tool_arg_models) == 7
    for model_cls in tool_arg_models:
        assert model_cls.model_config.get("extra") == "forbid", (
            f"{model_cls.__name__} must set ConfigDict(extra='forbid')"
        )


def test_analytical_window_policy_defaults_remain_bounded() -> None:
    """Verify central calendar-day policy constants match documented safety bounds."""
    assert DEFAULT_MAX_OVERVIEW_DAYS == 366
    assert DEFAULT_MAX_COMPARISON_DAYS == 180
    assert DEFAULT_MAX_COHORT_DAYS == 180
