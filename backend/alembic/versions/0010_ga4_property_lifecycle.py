"""Add ga4_property_id, lifecycle_status, and is_preferred to analytics_properties.

Revision ID: 0010_ga4_property_lifecycle
Revises: 0009_localization_snapshot_fb
Create Date: 2026-11-24 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0010_ga4_property_lifecycle"
down_revision: str | Sequence[str] | None = "0009_localization_snapshot_fb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Extend analytics_properties with GA4 property identity, lifecycle, and default flag."""
    op.add_column(
        "analytics_properties",
        sa.Column("ga4_property_id", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "analytics_properties",
        sa.Column(
            "lifecycle_status",
            sa.String(length=32),
            nullable=False,
            server_default="active",
        ),
    )
    op.add_column(
        "analytics_properties",
        sa.Column(
            "is_preferred",
            sa.Boolean(),
            nullable=False,
            server_default="false",
        ),
    )
    op.create_check_constraint(
        op.f("ck_analytics_properties_ck_analytics_properties_lifecycle"),
        "analytics_properties",
        "lifecycle_status IN ('active', 'legacy')",
    )
    op.create_index(
        "uq_analytics_properties_ga4_property_id",
        "analytics_properties",
        ["ga4_property_id"],
        unique=True,
        postgresql_where=sa.text("ga4_property_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Revert GA4 property identity, lifecycle, and default flag columns."""
    op.drop_index(
        "uq_analytics_properties_ga4_property_id",
        table_name="analytics_properties",
        postgresql_where=sa.text("ga4_property_id IS NOT NULL"),
    )
    op.drop_constraint(
        op.f("ck_analytics_properties_ck_analytics_properties_lifecycle"),
        "analytics_properties",
        type_="check",
    )
    op.drop_column("analytics_properties", "is_preferred")
    op.drop_column("analytics_properties", "lifecycle_status")
    op.drop_column("analytics_properties", "ga4_property_id")
