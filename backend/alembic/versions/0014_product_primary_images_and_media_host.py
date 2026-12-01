"""Add nullable primary image fields on source_products and media_delivery_host on source_systems.

Revision ID: 0014_product_images
Revises: 0013_id_hist_and_hosts
Create Date: 2026-11-30 19:35:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0014_product_images"
down_revision: str | Sequence[str] | None = "0013_id_hist_and_hosts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add schema-only nullable media delivery host and normalized primary image columns."""
    op.add_column(
        "source_systems",
        sa.Column("media_delivery_host", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "source_products",
        sa.Column("primary_image_url", sa.String(length=1024), nullable=True),
    )
    op.add_column(
        "source_products",
        sa.Column("primary_thumbnail_url", sa.String(length=1024), nullable=True),
    )
    op.add_column(
        "source_products",
        sa.Column("primary_image_alt", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "source_products",
        sa.Column("primary_image_external_id", sa.String(length=128), nullable=True),
    )


def downgrade() -> None:
    """Drop normalized primary image columns and media_delivery_host."""
    op.drop_column("source_products", "primary_image_external_id")
    op.drop_column("source_products", "primary_image_alt")
    op.drop_column("source_products", "primary_thumbnail_url")
    op.drop_column("source_products", "primary_image_url")
    op.drop_column("source_systems", "media_delivery_host")
