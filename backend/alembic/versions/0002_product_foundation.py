"""Create source-aware product foundation tables.

Revision ID: 0002_product_foundation
Revises: 0001_initial_bootstrap
Create Date: 2026-11-14 21:20:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002_product_foundation"
down_revision: str | Sequence[str] | None = "0001_initial_bootstrap"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create source_systems, canonical_products, ingestion_runs, and source_products."""
    op.create_table(
        "source_systems",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_systems")),
        sa.UniqueConstraint("code", name=op.f("uq_source_systems_code")),
    )

    op.create_table(
        "canonical_products",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("canonical_slug", sa.String(length=255), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_canonical_products")),
        sa.UniqueConstraint("canonical_slug", name=op.f("uq_canonical_products_canonical_slug")),
    )

    op.create_table(
        "ingestion_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source_system_id", sa.Integer(), nullable=False),
        sa.Column("fixture_name", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("records_total", sa.Integer(), nullable=False),
        sa.Column("records_created", sa.Integer(), nullable=False),
        sa.Column("records_updated", sa.Integer(), nullable=False),
        sa.Column("records_unchanged", sa.Integer(), nullable=False),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["source_system_id"],
            ["source_systems.id"],
            name=op.f("fk_ingestion_runs_source_system_id_source_systems"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ingestion_runs")),
    )
    op.create_index(
        op.f("ix_ingestion_runs_source_system_id"),
        "ingestion_runs",
        ["source_system_id"],
        unique=False,
    )

    op.create_table(
        "source_products",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source_system_id", sa.Integer(), nullable=False),
        sa.Column("canonical_product_id", sa.Integer(), nullable=False),
        sa.Column("last_imported_run_id", sa.Integer(), nullable=True),
        sa.Column("external_id", sa.String(length=128), nullable=False),
        sa.Column("sku", sa.String(length=128), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("product_type", sa.String(length=32), nullable=False),
        sa.Column("price_amount", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("stock_status", sa.String(length=32), nullable=False),
        sa.Column("category_name", sa.String(length=128), nullable=True),
        sa.Column("permalink", sa.String(length=512), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("raw_payload", sa.JSON(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["canonical_product_id"],
            ["canonical_products.id"],
            name=op.f("fk_source_products_canonical_product_id_canonical_products"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["last_imported_run_id"],
            ["ingestion_runs.id"],
            name=op.f("fk_source_products_last_imported_run_id_ingestion_runs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_system_id"],
            ["source_systems.id"],
            name=op.f("fk_source_products_source_system_id_source_systems"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_products")),
        sa.UniqueConstraint(
            "source_system_id",
            "external_id",
            name="uq_source_products_source_ext",
        ),
    )
    op.create_index(
        op.f("ix_source_products_canonical_product_id"),
        "source_products",
        ["canonical_product_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_source_products_source_system_id"),
        "source_products",
        ["source_system_id"],
        unique=False,
    )
    op.create_index("ix_source_products_sku", "source_products", ["sku"], unique=False)
    op.create_index("ix_source_products_status", "source_products", ["status"], unique=False)
    op.create_index(
        "ix_source_products_stock_status",
        "source_products",
        ["stock_status"],
        unique=False,
    )


def downgrade() -> None:
    """Drop source-aware product foundation tables."""
    op.drop_index("ix_source_products_stock_status", table_name="source_products")
    op.drop_index("ix_source_products_status", table_name="source_products")
    op.drop_index("ix_source_products_sku", table_name="source_products")
    op.drop_index(op.f("ix_source_products_source_system_id"), table_name="source_products")
    op.drop_index(op.f("ix_source_products_canonical_product_id"), table_name="source_products")
    op.drop_table("source_products")
    op.drop_index(op.f("ix_ingestion_runs_source_system_id"), table_name="ingestion_runs")
    op.drop_table("ingestion_runs")
    op.drop_table("canonical_products")
    op.drop_table("source_systems")
