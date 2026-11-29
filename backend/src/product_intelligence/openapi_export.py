"""Deterministic OpenAPI 3.1 schema exporter and drift checker (no DB or server required)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from product_intelligence.infrastructure.config import get_settings
from product_intelligence.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OPENAPI_OUTPUT = REPO_ROOT / "docs" / "api" / "openapi.v1.json"


def build_openapi_document() -> dict[str, object]:
    """Build the FastAPI OpenAPI document in non-production mode without DB I/O."""
    prev_env = os.environ.get("APP_ENV")
    os.environ["APP_ENV"] = "development"
    get_settings.cache_clear()
    try:
        app = create_app()
        return app.openapi()
    finally:
        if prev_env is None:
            os.environ.pop("APP_ENV", None)
        else:
            os.environ["APP_ENV"] = prev_env
        get_settings.cache_clear()


def render_openapi_json() -> str:
    """Serialize the OpenAPI document deterministically for VCS & CI drift detection."""
    return json.dumps(build_openapi_document(), indent=2, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export or verify the deterministic PIP OpenAPI specification."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OPENAPI_OUTPUT,
        help="Target path for exported OpenAPI JSON.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify committed OpenAPI JSON matches current FastAPI app schema without writing.",
    )
    args = parser.parse_args(argv)
    rendered = render_openapi_json()

    if args.check:
        if not args.output.exists():
            print(f"OpenAPI spec file missing: {args.output}", file=sys.stderr)
            return 1
        existing = args.output.read_text(encoding="utf-8")
        if existing != rendered:
            print(
                f"OpenAPI schema drift detected in {args.output}. "
                "Re-export via: cd backend && uv run python -m product_intelligence.openapi_export",
                file=sys.stderr,
            )
            return 1
        print(f"OpenAPI schema matches cleanly ({args.output}).")
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered, encoding="utf-8")
    print(f"Exported deterministic OpenAPI specification to {args.output}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
