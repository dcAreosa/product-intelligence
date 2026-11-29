import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from product_intelligence.infrastructure.config import get_settings, validate_test_database_name

_BACKEND_DIR = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session", autouse=True)
def _isolated_test_database() -> Iterator[str]:
    """Ensure all integration tests run against an isolated, migrated test database."""
    target_db = validate_test_database_name(
        os.environ.get("TEST_POSTGRES_DB", "product_intelligence_test")
    )

    get_settings.cache_clear()
    base_settings = get_settings()

    admin_dsn = (
        f"postgresql://{base_settings.postgres_user}:{base_settings.postgres_password}"
        f"@{base_settings.postgres_host}:{base_settings.postgres_port}/postgres"
    )
    with psycopg.connect(admin_dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (target_db,))
        if cur.fetchone() is None:
            cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(target_db)))

    prev_db = os.environ.get("POSTGRES_DB")
    os.environ["POSTGRES_DB"] = target_db
    get_settings.cache_clear()

    env = dict(os.environ)
    env["POSTGRES_DB"] = target_db
    subprocess.run(
        ["uv", "run", "alembic", "upgrade", "head"],
        cwd=str(_BACKEND_DIR),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    test_dsn = (
        f"postgresql://{base_settings.postgres_user}:{base_settings.postgres_password}"
        f"@{base_settings.postgres_host}:{base_settings.postgres_port}/{target_db}"
    )
    with psycopg.connect(test_dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT tablename
            FROM pg_tables
            WHERE schemaname = 'public' AND tablename <> 'alembic_version'
            ORDER BY tablename
            """
        )
        tables = [row[0] for row in cur.fetchall()]
        if tables:
            stmt = sql.SQL("TRUNCATE TABLE {} RESTART IDENTITY CASCADE").format(
                sql.SQL(", ").join(sql.Identifier(t) for t in tables)
            )
            cur.execute(stmt)

    try:
        yield target_db
    finally:
        if prev_db is None:
            os.environ.pop("POSTGRES_DB", None)
        else:
            os.environ["POSTGRES_DB"] = prev_db
        get_settings.cache_clear()
