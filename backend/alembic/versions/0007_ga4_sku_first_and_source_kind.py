"""Add source_kind to analytics_properties and sku_then_external_id strategy.

Revision ID: 0007_ga4_sku_first_and_source_kind
Revises: 0006_woocommerce_simple_products
Create Date: 2026-11-15 21:35:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0007_ga4_sku_first_source_kind"
down_revision: str | Sequence[str] | None = "0006_woocommerce_simple_products"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Extend analytics_properties with source_kind and sku_then_external_id strategy."""
    op.add_column(
        "analytics_properties",
        sa.Column(
            "source_kind",
            sa.String(length=32),
            nullable=False,
            server_default="synthetic",
        ),
    )
    op.create_check_constraint(
        op.f("ck_analytics_properties_ck_analytics_properties_source_kind"),
        "analytics_properties",
        "source_kind IN ('synthetic', 'ga4_data_api')",
    )
    op.drop_constraint(
        op.f("ck_analytics_properties_ck_analytics_properties_strategy"),
        "analytics_properties",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_analytics_properties_ck_analytics_properties_strategy"),
        "analytics_properties",
        "item_id_strategy IN ('external_id', 'sku', 'sku_then_external_id')",
    )


def downgrade() -> None:
    """Revert source_kind and sku_then_external_id strategy."""
    op.drop_constraint(
        op.f("ck_analytics_properties_ck_analytics_properties_strategy"),
        "analytics_properties",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_analytics_properties_ck_analytics_properties_strategy"),
        "analytics_properties",
        "item_id_strategy IN ('external_id', 'sku')",
    )
    op.drop_constraint(
        op.f("ck_analytics_properties_ck_analytics_properties_source_kind"),
        "analytics_properties",
        type_="check",
    )
    op.drop_column("analytics_properties", "source_kind")
