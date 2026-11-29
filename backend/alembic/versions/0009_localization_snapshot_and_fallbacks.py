"""Add localization snapshot metadata, WPML fallback alias type, and localization_sync_runs.

Revision ID: 0009_localization_snapshot_fb
Revises: 0008_gsc_analytics_url_aliases
Create Date: 2026-11-22 16:55:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0009_localization_snapshot_fb"
down_revision: str | Sequence[str] | None = "0008_gsc_analytics_url_aliases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Extend source_product_url_aliases and create localization_sync_runs."""
    op.add_column(
        "source_product_url_aliases",
        sa.Column("wpml_trid", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "source_product_url_aliases",
        sa.Column("localized_post_id", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "source_product_url_aliases",
        sa.Column("localized_post_status", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "source_product_url_aliases",
        sa.Column("snapshot_id", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "source_product_url_aliases",
        sa.Column("verification_method", sa.String(length=64), nullable=True),
    )
    op.drop_constraint(
        "ck_source_product_url_aliases_type",
        "source_product_url_aliases",
        type_="check",
    )
    op.create_check_constraint(
        "ck_source_product_url_aliases_type",
        "source_product_url_aliases",
        "alias_type IN ('wpml_translation', 'wpml_display_fallback', "
        "'historical_redirect', 'canonical_alias')",
    )

    op.create_table(
        "localization_sync_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source_system_id", sa.Integer(), nullable=False),
        sa.Column("snapshot_id", sa.String(length=128), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("snapshot_mode", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("primary_validated", sa.Integer(), nullable=False),
        sa.Column("primary_missing", sa.Integer(), nullable=False),
        sa.Column("records_total", sa.Integer(), nullable=False),
        sa.Column("records_created", sa.Integer(), nullable=False),
        sa.Column("records_updated", sa.Integer(), nullable=False),
        sa.Column("records_unchanged", sa.Integer(), nullable=False),
        sa.Column("records_deactivated", sa.Integer(), nullable=False),
        sa.Column("records_skipped", sa.Integer(), nullable=False),
        sa.Column("records_conflicted", sa.Integer(), nullable=False),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "snapshot_mode IN ('complete', 'partial')",
            name="ck_localization_sync_runs_mode",
        ),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name="ck_localization_sync_runs_status",
        ),
        sa.ForeignKeyConstraint(["source_system_id"], ["source_systems.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_localization_sync_runs_source_system_id"),
        "localization_sync_runs",
        ["source_system_id"],
    )


def downgrade() -> None:
    """Revert localization_sync_runs and alias metadata columns."""
    op.drop_index(
        op.f("ix_localization_sync_runs_source_system_id"),
        table_name="localization_sync_runs",
    )
    op.drop_table("localization_sync_runs")

    op.drop_constraint(
        "ck_source_product_url_aliases_type",
        "source_product_url_aliases",
        type_="check",
    )
    op.create_check_constraint(
        "ck_source_product_url_aliases_type",
        "source_product_url_aliases",
        "alias_type IN ('wpml_translation', 'historical_redirect', 'canonical_alias')",
    )
    op.drop_column("source_product_url_aliases", "verification_method")
    op.drop_column("source_product_url_aliases", "snapshot_id")
    op.drop_column("source_product_url_aliases", "localized_post_status")
    op.drop_column("source_product_url_aliases", "localized_post_id")
    op.drop_column("source_product_url_aliases", "wpml_trid")
