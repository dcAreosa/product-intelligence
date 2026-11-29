"""Add GA4 analytics properties, import runs, and item daily facts tables.

Revision ID: 0005_ga4_analytics
Revises: 0004_reconciliation_checks
Create Date: 2026-11-14 22:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0005_ga4_analytics"
down_revision: str | Sequence[str] | None = "0004_reconciliation_checks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create GA4 analytics tables and constraints."""
    op.create_table(
        "analytics_properties",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("property_code", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=False),
        sa.Column("time_zone", sa.String(length=64), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("eligible_source_codes", sa.JSON(), nullable=False),
        sa.Column("item_id_strategy", sa.String(length=32), nullable=False),
        sa.Column("config_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "item_id_strategy IN ('external_id', 'sku')",
            name=op.f("ck_analytics_properties_ck_analytics_properties_strategy"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analytics_properties")),
        sa.UniqueConstraint("property_code", name=op.f("uq_analytics_properties_property_code")),
    )

    op.create_table(
        "analytics_import_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("property_id", sa.Integer(), nullable=False),
        sa.Column("report_definition", sa.String(length=64), nullable=False),
        sa.Column("fixture_name", sa.String(length=255), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("date_start", sa.Date(), nullable=False),
        sa.Column("date_end", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("records_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("records_created", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("records_updated", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("records_unchanged", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("records_removed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("quality_metadata", sa.JSON(), nullable=False),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name=op.f("ck_analytics_import_runs_ck_analytics_import_runs_status"),
        ),
        sa.ForeignKeyConstraint(
            ["property_id"],
            ["analytics_properties.id"],
            name=op.f("fk_analytics_import_runs_property_id_analytics_properties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analytics_import_runs")),
    )
    op.create_index(
        op.f("ix_analytics_import_runs_property_id"),
        "analytics_import_runs",
        ["property_id"],
        unique=False,
    )

    op.create_table(
        "ga4_item_daily_facts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("property_id", sa.Integer(), nullable=False),
        sa.Column("last_import_run_id", sa.Integer(), nullable=True),
        sa.Column("report_definition", sa.String(length=64), nullable=False),
        sa.Column("report_date", sa.Date(), nullable=False),
        sa.Column("item_id", sa.String(length=255), nullable=False),
        sa.Column("item_variant", sa.String(length=255), nullable=True),
        sa.Column("normalized_item_variant", sa.String(length=255), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("items_viewed", sa.Integer(), nullable=False),
        sa.Column("items_added_to_cart", sa.Integer(), nullable=False),
        sa.Column("items_purchased", sa.Integer(), nullable=False),
        sa.Column("item_revenue", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "items_viewed >= 0",
            name=op.f("ck_ga4_item_daily_facts_ck_ga4_facts_items_viewed_nonneg"),
        ),
        sa.CheckConstraint(
            "items_added_to_cart >= 0",
            name=op.f("ck_ga4_item_daily_facts_ck_ga4_facts_items_atc_nonneg"),
        ),
        sa.CheckConstraint(
            "items_purchased >= 0",
            name=op.f("ck_ga4_item_daily_facts_ck_ga4_facts_items_purchased_nonneg"),
        ),
        sa.ForeignKeyConstraint(
            ["last_import_run_id"],
            ["analytics_import_runs.id"],
            name=op.f("fk_ga4_item_daily_facts_last_import_run_id_analytics_import_runs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["property_id"],
            ["analytics_properties.id"],
            name=op.f("fk_ga4_item_daily_facts_property_id_analytics_properties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ga4_item_daily_facts")),
        sa.UniqueConstraint(
            "property_id",
            "report_definition",
            "report_date",
            "item_id",
            "normalized_item_variant",
            "currency_code",
            name="uq_ga4_item_daily_facts_grain",
        ),
    )
    op.create_index(
        "ix_ga4_facts_item_id",
        "ga4_item_daily_facts",
        ["item_id"],
        unique=False,
    )
    op.create_index(
        "ix_ga4_facts_prop_date",
        "ga4_item_daily_facts",
        ["property_id", "report_date"],
        unique=False,
    )
    op.create_index(
        op.f("ix_ga4_item_daily_facts_property_id"),
        "ga4_item_daily_facts",
        ["property_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop GA4 analytics tables."""
    op.drop_index(op.f("ix_ga4_item_daily_facts_property_id"), table_name="ga4_item_daily_facts")
    op.drop_index("ix_ga4_facts_prop_date", table_name="ga4_item_daily_facts")
    op.drop_index("ix_ga4_facts_item_id", table_name="ga4_item_daily_facts")
    op.drop_table("ga4_item_daily_facts")
    op.drop_index(op.f("ix_analytics_import_runs_property_id"), table_name="analytics_import_runs")
    op.drop_table("analytics_import_runs")
    op.drop_table("analytics_properties")
