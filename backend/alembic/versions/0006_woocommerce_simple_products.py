"""Add WooCommerce simple-product metadata columns and skipped-record tracking.

Revision ID: 0006_woocommerce_simple_products
Revises: 0005_ga4_analytics
Create Date: 2026-11-14 23:45:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0006_woocommerce_simple_products"
down_revision: str | Sequence[str] | None = "0005_ga4_analytics"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Extend ingestion_runs and source_products for WooCommerce simple-product sync."""
    op.add_column(
        "ingestion_runs",
        sa.Column("records_skipped", sa.Integer(), nullable=False, server_default="0"),
    )

    op.add_column(
        "source_products",
        sa.Column("dcatalogo_id", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "source_products",
        sa.Column("language_code", sa.String(length=16), nullable=True),
    )
    op.add_column(
        "source_products",
        sa.Column("catalog_visibility", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "source_products",
        sa.Column("description", sa.Text(), nullable=True),
    )
    op.add_column(
        "source_products",
        sa.Column("short_description", sa.Text(), nullable=True),
    )
    op.add_column(
        "source_products",
        sa.Column("regular_price_amount", sa.Numeric(precision=12, scale=2), nullable=True),
    )
    op.add_column(
        "source_products",
        sa.Column("sale_price_amount", sa.Numeric(precision=12, scale=2), nullable=True),
    )
    op.add_column(
        "source_products",
        sa.Column("stock_quantity", sa.Integer(), nullable=True),
    )
    op.add_column(
        "source_products",
        sa.Column("manage_stock", sa.Boolean(), nullable=True),
    )
    op.add_column(
        "source_products",
        sa.Column("virtual", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column(
        "source_products",
        sa.Column("downloadable", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column(
        "source_products",
        sa.Column("attributes", sa.JSON(), nullable=True),
    )
    op.add_column(
        "source_products",
        sa.Column("source_modified_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "source_products",
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
    )

    op.create_index("ix_source_products_dcatalogo_id", "source_products", ["dcatalogo_id"])
    op.create_index("ix_source_products_language_code", "source_products", ["language_code"])
    op.create_index("ix_source_products_is_active", "source_products", ["is_active"])


def downgrade() -> None:
    """Revert WooCommerce simple-product extensions."""
    op.drop_index("ix_source_products_is_active", table_name="source_products")
    op.drop_index("ix_source_products_language_code", table_name="source_products")
    op.drop_index("ix_source_products_dcatalogo_id", table_name="source_products")

    op.drop_column("source_products", "is_active")
    op.drop_column("source_products", "source_modified_at")
    op.drop_column("source_products", "attributes")
    op.drop_column("source_products", "downloadable")
    op.drop_column("source_products", "virtual")
    op.drop_column("source_products", "manage_stock")
    op.drop_column("source_products", "stock_quantity")
    op.drop_column("source_products", "sale_price_amount")
    op.drop_column("source_products", "regular_price_amount")
    op.drop_column("source_products", "short_description")
    op.drop_column("source_products", "description")
    op.drop_column("source_products", "catalog_visibility")
    op.drop_column("source_products", "language_code")
    op.drop_column("source_products", "dcatalogo_id")

    op.drop_column("ingestion_runs", "records_skipped")
