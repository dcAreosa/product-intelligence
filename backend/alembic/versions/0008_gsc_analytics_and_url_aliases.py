"""Add GSC properties, import runs, page daily facts, and source product URL aliases.

Revision ID: 0008_gsc_analytics_url_aliases
Revises: 0007_ga4_sku_first_source_kind
Create Date: 2026-11-22 16:15:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0008_gsc_analytics_url_aliases"
down_revision: str | Sequence[str] | None = "0007_ga4_sku_first_source_kind"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create source_product_url_aliases, gsc_properties, gsc_import_runs, gsc_page_daily_facts."""
    op.create_table(
        "source_product_url_aliases",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source_system_id", sa.Integer(), nullable=False),
        sa.Column("source_product_id", sa.Integer(), nullable=False),
        sa.Column("normalized_path", sa.String(length=1024), nullable=False),
        sa.Column("reference_url", sa.String(length=2048), nullable=False),
        sa.Column("language_code", sa.String(length=16), nullable=False),
        sa.Column("alias_type", sa.String(length=32), nullable=False),
        sa.Column("provenance", sa.String(length=128), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "alias_type IN ('wpml_translation', 'historical_redirect', 'canonical_alias')",
            name="ck_source_product_url_aliases_type",
        ),
        sa.ForeignKeyConstraint(["source_product_id"], ["source_products.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_system_id"], ["source_systems.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source_system_id",
            "normalized_path",
            "source_product_id",
            name="uq_source_product_url_aliases_key",
        ),
    )
    op.create_index(
        "ix_source_product_url_aliases_lookup",
        "source_product_url_aliases",
        ["source_system_id", "normalized_path"],
    )
    op.create_index(
        op.f("ix_source_product_url_aliases_source_product_id"),
        "source_product_url_aliases",
        ["source_product_id"],
    )
    op.create_index(
        op.f("ix_source_product_url_aliases_source_system_id"),
        "source_product_url_aliases",
        ["source_system_id"],
    )

    op.create_table(
        "gsc_properties",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("property_code", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=False),
        sa.Column("site_url", sa.String(length=255), nullable=False),
        sa.Column("canonical_hosts", sa.JSON(), nullable=False),
        sa.Column("snapshot_hosts", sa.JSON(), nullable=False),
        sa.Column("eligible_source_codes", sa.JSON(), nullable=False),
        sa.Column("search_type", sa.String(length=32), server_default="web", nullable=False),
        sa.Column("source_kind", sa.String(length=32), server_default="gsc_api", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "search_type IN ('web', 'image', 'video', 'news', 'discover', 'googleNews')",
            name="ck_gsc_properties_search_type",
        ),
        sa.CheckConstraint(
            "source_kind IN ('synthetic', 'gsc_api')",
            name="ck_gsc_properties_source_kind",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("property_code"),
    )

    op.create_table(
        "gsc_import_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("gsc_property_id", sa.Integer(), nullable=False),
        sa.Column("report_definition", sa.String(length=64), nullable=False),
        sa.Column("fixture_name", sa.String(length=255), nullable=False),
        sa.Column("date_start", sa.Date(), nullable=False),
        sa.Column("date_end", sa.Date(), nullable=False),
        sa.Column("search_type", sa.String(length=32), nullable=False),
        sa.Column("data_state", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("records_total", sa.Integer(), nullable=False),
        sa.Column("records_created", sa.Integer(), nullable=False),
        sa.Column("records_updated", sa.Integer(), nullable=False),
        sa.Column("records_unchanged", sa.Integer(), nullable=False),
        sa.Column("records_removed", sa.Integer(), nullable=False),
        sa.Column("quality_metadata", sa.JSON(), nullable=False),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name="ck_gsc_import_runs_status",
        ),
        sa.CheckConstraint(
            "data_state IN ('final', 'all')",
            name="ck_gsc_import_runs_data_state",
        ),
        sa.ForeignKeyConstraint(["gsc_property_id"], ["gsc_properties.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_gsc_import_runs_gsc_property_id"),
        "gsc_import_runs",
        ["gsc_property_id"],
    )

    op.create_table(
        "gsc_page_daily_facts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("gsc_property_id", sa.Integer(), nullable=False),
        sa.Column("last_import_run_id", sa.Integer(), nullable=True),
        sa.Column("report_definition", sa.String(length=64), nullable=False),
        sa.Column("report_date", sa.Date(), nullable=False),
        sa.Column("search_type", sa.String(length=32), nullable=False),
        sa.Column("raw_page_url", sa.String(length=2048), nullable=False),
        sa.Column("normalized_path", sa.String(length=1024), nullable=False),
        sa.Column("clicks", sa.Integer(), nullable=False),
        sa.Column("impressions", sa.Integer(), nullable=False),
        sa.Column("reported_position", sa.Numeric(precision=10, scale=4), nullable=False),
        sa.Column("position_impressions_sum", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("clicks >= 0", name="ck_gsc_facts_clicks_nonneg"),
        sa.CheckConstraint("impressions >= 0", name="ck_gsc_facts_impressions_nonneg"),
        sa.ForeignKeyConstraint(["gsc_property_id"], ["gsc_properties.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["last_import_run_id"], ["gsc_import_runs.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "gsc_property_id",
            "report_definition",
            "report_date",
            "search_type",
            "raw_page_url",
            name="uq_gsc_page_daily_facts_grain",
        ),
    )
    op.create_index(
        op.f("ix_gsc_page_daily_facts_gsc_property_id"),
        "gsc_page_daily_facts",
        ["gsc_property_id"],
    )
    op.create_index(
        "ix_gsc_facts_prop_date",
        "gsc_page_daily_facts",
        ["gsc_property_id", "report_date"],
    )
    op.create_index(
        "ix_gsc_facts_normalized_path",
        "gsc_page_daily_facts",
        ["normalized_path"],
    )


def downgrade() -> None:
    """Drop GSC tables and source_product_url_aliases."""
    op.drop_index("ix_gsc_facts_normalized_path", table_name="gsc_page_daily_facts")
    op.drop_index("ix_gsc_facts_prop_date", table_name="gsc_page_daily_facts")
    op.drop_index(
        op.f("ix_gsc_page_daily_facts_gsc_property_id"), table_name="gsc_page_daily_facts"
    )
    op.drop_table("gsc_page_daily_facts")

    op.drop_index(op.f("ix_gsc_import_runs_gsc_property_id"), table_name="gsc_import_runs")
    op.drop_table("gsc_import_runs")

    op.drop_table("gsc_properties")

    op.drop_index(
        op.f("ix_source_product_url_aliases_source_system_id"),
        table_name="source_product_url_aliases",
    )
    op.drop_index(
        op.f("ix_source_product_url_aliases_source_product_id"),
        table_name="source_product_url_aliases",
    )
    op.drop_index("ix_source_product_url_aliases_lookup", table_name="source_product_url_aliases")
    op.drop_table("source_product_url_aliases")
