"""Normalize source-scoped product category identity and product-category relations.

Revision ID: 0011_normalized_categories
Revises: 0010_ga4_property_lifecycle
Create Date: 2026-11-24 16:15:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0011_normalized_categories"
down_revision: str | Sequence[str] | None = "0010_ga4_property_lifecycle"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create normalized category tables and backfill from persisted source_products."""
    op.create_table(
        "source_categories",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source_system_id", sa.Integer(), nullable=False),
        sa.Column("external_category_id", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("slug", sa.String(length=255), nullable=True),
        sa.Column(
            "is_authoritative_id",
            sa.Boolean(),
            nullable=False,
            server_default="true",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.ForeignKeyConstraint(["source_system_id"], ["source_systems.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_categories")),
        sa.UniqueConstraint(
            "source_system_id",
            "external_category_id",
            name="uq_source_categories_source_ext_id",
        ),
    )
    op.create_index(
        "ix_source_categories_source_name",
        "source_categories",
        ["source_system_id", "name"],
        unique=False,
    )
    op.create_index(
        "ix_source_categories_source_slug",
        "source_categories",
        ["source_system_id", "slug"],
        unique=False,
    )

    op.create_table(
        "source_product_categories",
        sa.Column("source_product_id", sa.Integer(), nullable=False),
        sa.Column("source_category_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default="false"),
        sa.ForeignKeyConstraint(
            ["source_category_id"], ["source_categories.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["source_product_id"], ["source_products.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint(
            "source_product_id",
            "source_category_id",
            name=op.f("pk_source_product_categories"),
        ),
    )
    op.create_index(
        "ix_source_product_categories_cat_prod",
        "source_product_categories",
        ["source_category_id", "source_product_id"],
        unique=False,
    )

    # Backfill categories from raw_payload['categories'] arrays (authoritative external IDs)
    op.execute(
        sa.text(
            """
            WITH extracted_raw AS MATERIALIZED (
                SELECT
                    sp.id AS source_product_id,
                    sp.source_system_id,
                    CASE
                        WHEN NULLIF(TRIM(COALESCE(c.obj ->> 'id', '')), '') IS NOT NULL
                            THEN LEFT(TRIM(c.obj ->> 'id'), 128)
                        ELSE 'name:' || LEFT(TRIM(c.obj ->> 'name'), 120)
                    END AS external_category_id,
                    LEFT(TRIM(c.obj ->> 'name'), 255) AS cat_name,
                    NULLIF(LEFT(TRIM(COALESCE(c.obj ->> 'slug', '')), 255), '') AS cat_slug,
                    (
                        NULLIF(TRIM(COALESCE(c.obj ->> 'id', '')), '') IS NOT NULL
                    ) AS is_authoritative_id,
                    (c.ord - 1)::integer AS pos
                FROM source_products sp
                CROSS JOIN LATERAL json_array_elements(sp.raw_payload -> 'categories')
                    WITH ORDINALITY AS c(obj, ord)
                WHERE sp.raw_payload IS NOT NULL
                  AND json_typeof(sp.raw_payload -> 'categories') = 'array'
                  AND json_typeof(c.obj) = 'object'
                  AND NULLIF(TRIM(COALESCE(c.obj ->> 'name', '')), '') IS NOT NULL
            ),
            dedup_cats AS (
                SELECT DISTINCT ON (source_system_id, external_category_id)
                    source_system_id,
                    external_category_id,
                    cat_name,
                    cat_slug,
                    is_authoritative_id
                FROM extracted_raw
                ORDER BY source_system_id, external_category_id, pos ASC
            )
            INSERT INTO source_categories (
                source_system_id,
                external_category_id,
                name,
                slug,
                is_authoritative_id
            )
            SELECT
                source_system_id,
                external_category_id,
                cat_name,
                cat_slug,
                is_authoritative_id
            FROM dedup_cats
            ON CONFLICT (source_system_id, external_category_id) DO UPDATE SET
                name = EXCLUDED.name,
                slug = COALESCE(EXCLUDED.slug, source_categories.slug),
                is_authoritative_id = EXCLUDED.is_authoritative_id
            """
        )
    )

    op.execute(
        sa.text(
            """
            WITH extracted_raw AS MATERIALIZED (
                SELECT
                    sp.id AS source_product_id,
                    sp.source_system_id,
                    CASE
                        WHEN NULLIF(TRIM(COALESCE(c.obj ->> 'id', '')), '') IS NOT NULL
                            THEN LEFT(TRIM(c.obj ->> 'id'), 128)
                        ELSE 'name:' || LEFT(TRIM(c.obj ->> 'name'), 120)
                    END AS external_category_id,
                    (c.ord - 1)::integer AS pos
                FROM source_products sp
                CROSS JOIN LATERAL json_array_elements(sp.raw_payload -> 'categories')
                    WITH ORDINALITY AS c(obj, ord)
                WHERE sp.raw_payload IS NOT NULL
                  AND json_typeof(sp.raw_payload -> 'categories') = 'array'
                  AND json_typeof(c.obj) = 'object'
                  AND NULLIF(TRIM(COALESCE(c.obj ->> 'name', '')), '') IS NOT NULL
            ),
            dedup_links AS MATERIALIZED (
                SELECT DISTINCT ON (er.source_product_id, sc.id)
                    er.source_product_id,
                    sc.id AS source_category_id,
                    er.pos
                FROM extracted_raw er
                JOIN source_categories sc
                  ON sc.source_system_id = er.source_system_id
                 AND sc.external_category_id = er.external_category_id
                ORDER BY er.source_product_id, sc.id, er.pos ASC
            ),
            ranked_links AS (
                SELECT
                    source_product_id,
                    source_category_id,
                    (
                        ROW_NUMBER() OVER (PARTITION BY source_product_id ORDER BY pos ASC) - 1
                    )::integer AS final_pos
                FROM dedup_links
            )
            INSERT INTO source_product_categories (
                source_product_id,
                source_category_id,
                position,
                is_primary
            )
            SELECT
                source_product_id,
                source_category_id,
                final_pos,
                (final_pos = 0)
            FROM ranked_links
            ON CONFLICT (source_product_id, source_category_id) DO NOTHING
            """
        )
    )

    # Backfill fallback categories for legacy/synthetic products lacking raw_payload['categories']
    op.execute(
        sa.text(
            """
            WITH fallback_products AS MATERIALIZED (
                SELECT
                    sp.id AS source_product_id,
                    sp.source_system_id,
                    'name:' || LEFT(TRIM(sp.category_name), 120) AS external_category_id,
                    LEFT(TRIM(sp.category_name), 255) AS cat_name
                FROM source_products sp
                WHERE NULLIF(TRIM(COALESCE(sp.category_name, '')), '') IS NOT NULL
                  AND (
                    sp.raw_payload IS NULL
                    OR json_typeof(sp.raw_payload -> 'categories') IS DISTINCT FROM 'array'
                    OR json_array_length(sp.raw_payload -> 'categories') = 0
                )
            )
            INSERT INTO source_categories (
                source_system_id,
                external_category_id,
                name,
                slug,
                is_authoritative_id
            )
            SELECT DISTINCT
                source_system_id,
                external_category_id,
                cat_name,
                NULL,
                false
            FROM fallback_products
            ON CONFLICT (source_system_id, external_category_id) DO NOTHING
            """
        )
    )

    op.execute(
        sa.text(
            """
            WITH fallback_products AS MATERIALIZED (
                SELECT
                    sp.id AS source_product_id,
                    sp.source_system_id,
                    'name:' || LEFT(TRIM(sp.category_name), 120) AS external_category_id
                FROM source_products sp
                WHERE NULLIF(TRIM(COALESCE(sp.category_name, '')), '') IS NOT NULL
                  AND (
                    sp.raw_payload IS NULL
                    OR json_typeof(sp.raw_payload -> 'categories') IS DISTINCT FROM 'array'
                    OR json_array_length(sp.raw_payload -> 'categories') = 0
                )
            )
            INSERT INTO source_product_categories (
                source_product_id,
                source_category_id,
                position,
                is_primary
            )
            SELECT
                fp.source_product_id,
                sc.id AS source_category_id,
                0,
                true
            FROM fallback_products fp
            JOIN source_categories sc
              ON sc.source_system_id = fp.source_system_id
             AND sc.external_category_id = fp.external_category_id
            ON CONFLICT (source_product_id, source_category_id) DO NOTHING
            """
        )
    )


def downgrade() -> None:
    """Drop normalized product category relation tables."""
    op.drop_index("ix_source_product_categories_cat_prod", table_name="source_product_categories")
    op.drop_table("source_product_categories")
    op.drop_index("ix_source_categories_source_slug", table_name="source_categories")
    op.drop_index("ix_source_categories_source_name", table_name="source_categories")
    op.drop_table("source_categories")
