"""Add source-scoped category hierarchy fields and source catalogue price tax basis.

Revision ID: 0015_cat_hier_price_tax
Revises: 0014_product_images
Create Date: 2026-12-03 11:15:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0015_cat_hier_price_tax"
down_revision: str | Sequence[str] | None = "0014_product_images"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add additive category hierarchy columns and source price tax basis metadata."""
    op.add_column(
        "source_systems",
        sa.Column(
            "price_tax_basis",
            sa.String(length=32),
            nullable=False,
            server_default="unspecified",
        ),
    )
    op.add_column(
        "source_systems",
        sa.Column("price_tax_basis_provenance", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "source_systems",
        sa.Column("price_tax_basis_verified_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_source_systems_price_tax_basis",
        "source_systems",
        "price_tax_basis IN ('tax_inclusive', 'tax_exclusive', 'unspecified')",
    )

    op.add_column(
        "source_categories",
        sa.Column("parent_external_category_id", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "source_categories",
        sa.Column("hierarchy_synced_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_source_categories_source_parent",
        "source_categories",
        ["source_system_id", "parent_external_category_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop additive category hierarchy columns and source price tax basis metadata."""
    op.drop_index("ix_source_categories_source_parent", table_name="source_categories")
    op.drop_column("source_categories", "hierarchy_synced_at")
    op.drop_column("source_categories", "parent_external_category_id")

    op.drop_constraint(
        "ck_source_systems_price_tax_basis",
        "source_systems",
        type_="check",
    )
    op.drop_column("source_systems", "price_tax_basis_verified_at")
    op.drop_column("source_systems", "price_tax_basis_provenance")
    op.drop_column("source_systems", "price_tax_basis")
