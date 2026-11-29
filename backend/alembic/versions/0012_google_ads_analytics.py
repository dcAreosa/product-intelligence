"""Add Google Ads accounts, import runs, campaign daily facts, and product daily facts.

Revision ID: 0012_google_ads_analytics
Revises: 0011_normalized_categories
Create Date: 2026-11-25 09:35:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0012_google_ads_analytics"
down_revision: str | Sequence[str] | None = "0011_normalized_categories"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create ads_accounts, ads_import_runs, ads_campaign_daily_facts, ads_product_daily_facts."""
    op.create_table(
        "ads_accounts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("account_code", sa.String(length=64), nullable=False),
        sa.Column("customer_id", sa.String(length=32), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("time_zone", sa.String(length=64), nullable=False),
        sa.Column("eligible_source_codes", sa.JSON(), nullable=False),
        sa.Column("merchant_ids", sa.JSON(), nullable=False),
        sa.Column("item_id_strategy", sa.String(length=32), server_default="sku", nullable=False),
        sa.Column(
            "source_kind",
            sa.String(length=32),
            server_default="google_ads_api",
            nullable=False,
        ),
        sa.Column(
            "lifecycle_status", sa.String(length=32), server_default="active", nullable=False
        ),
        sa.Column("is_preferred", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("config_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "item_id_strategy IN ('sku')",
            name=op.f("ck_ads_accounts_ck_ads_accounts_strategy"),
        ),
        sa.CheckConstraint(
            "source_kind IN ('google_ads_api', 'synthetic')",
            name=op.f("ck_ads_accounts_ck_ads_accounts_source_kind"),
        ),
        sa.CheckConstraint(
            "lifecycle_status IN ('active', 'legacy')",
            name=op.f("ck_ads_accounts_ck_ads_accounts_lifecycle"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ads_accounts")),
        sa.UniqueConstraint("account_code", name=op.f("uq_ads_accounts_account_code")),
        sa.UniqueConstraint("customer_id", name=op.f("uq_ads_accounts_customer_id")),
    )
    op.create_index(
        op.f("ix_ads_accounts_customer_id"), "ads_accounts", ["customer_id"], unique=True
    )

    op.create_table(
        "ads_import_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("report_type", sa.String(length=32), nullable=False),
        sa.Column("report_definition", sa.String(length=64), nullable=False),
        sa.Column("date_start", sa.Date(), nullable=False),
        sa.Column("date_end", sa.Date(), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("records_total", sa.Integer(), server_default="0", nullable=False),
        sa.Column("records_created", sa.Integer(), server_default="0", nullable=False),
        sa.Column("records_updated", sa.Integer(), server_default="0", nullable=False),
        sa.Column("records_unchanged", sa.Integer(), server_default="0", nullable=False),
        sa.Column("records_removed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("quality_metadata", sa.JSON(), nullable=False),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "report_type IN ('campaign', 'product', 'all')",
            name=op.f("ck_ads_import_runs_ck_ads_import_runs_report_type"),
        ),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name=op.f("ck_ads_import_runs_ck_ads_import_runs_status"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["ads_accounts.id"],
            name=op.f("fk_ads_import_runs_account_id_ads_accounts"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ads_import_runs")),
    )
    op.create_index(
        op.f("ix_ads_import_runs_account_id"), "ads_import_runs", ["account_id"], unique=False
    )

    op.create_table(
        "ads_campaign_daily_facts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("last_import_run_id", sa.Integer(), nullable=True),
        sa.Column("report_definition", sa.String(length=64), nullable=False),
        sa.Column("report_date", sa.Date(), nullable=False),
        sa.Column("campaign_id", sa.String(length=64), nullable=False),
        sa.Column("campaign_name", sa.String(length=255), nullable=False),
        sa.Column("campaign_status", sa.String(length=32), nullable=False),
        sa.Column("advertising_channel_type", sa.String(length=64), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("impressions", sa.BigInteger(), nullable=False),
        sa.Column("clicks", sa.BigInteger(), nullable=False),
        sa.Column("cost_micros", sa.BigInteger(), nullable=False),
        sa.Column("conversions", sa.Numeric(precision=14, scale=6), nullable=False),
        sa.Column("conversions_value", sa.Numeric(precision=14, scale=6), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "imported_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "impressions >= 0",
            name=op.f("ck_ads_campaign_daily_facts_ck_ads_camp_facts_impressions_nonneg"),
        ),
        sa.CheckConstraint(
            "clicks >= 0",
            name=op.f("ck_ads_campaign_daily_facts_ck_ads_camp_facts_clicks_nonneg"),
        ),
        sa.CheckConstraint(
            "cost_micros >= 0",
            name=op.f("ck_ads_campaign_daily_facts_ck_ads_camp_facts_cost_nonneg"),
        ),
        sa.CheckConstraint(
            "conversions >= 0",
            name=op.f("ck_ads_campaign_daily_facts_ck_ads_camp_facts_conversions_nonneg"),
        ),
        sa.CheckConstraint(
            "conversions_value >= 0",
            name=op.f("ck_ads_campaign_daily_facts_ck_ads_camp_facts_conv_val_nonneg"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["ads_accounts.id"],
            name=op.f("fk_ads_campaign_daily_facts_account_id_ads_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["last_import_run_id"],
            ["ads_import_runs.id"],
            name=op.f("fk_ads_campaign_daily_facts_last_import_run_id_ads_import_runs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ads_campaign_daily_facts")),
        sa.UniqueConstraint(
            "account_id",
            "report_definition",
            "report_date",
            "campaign_id",
            name="uq_ads_campaign_daily_facts_grain",
        ),
    )
    op.create_index(
        op.f("ix_ads_campaign_daily_facts_account_id"),
        "ads_campaign_daily_facts",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        "ix_ads_campaign_facts_account_date",
        "ads_campaign_daily_facts",
        ["account_id", "report_date"],
        unique=False,
    )
    op.create_index(
        "ix_ads_campaign_facts_campaign_id",
        "ads_campaign_daily_facts",
        ["campaign_id"],
        unique=False,
    )

    op.create_table(
        "ads_product_daily_facts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("last_import_run_id", sa.Integer(), nullable=True),
        sa.Column("report_definition", sa.String(length=64), nullable=False),
        sa.Column("report_date", sa.Date(), nullable=False),
        sa.Column("campaign_id", sa.String(length=64), nullable=False),
        sa.Column("campaign_name", sa.String(length=255), nullable=False),
        sa.Column("advertising_channel_type", sa.String(length=64), nullable=False),
        sa.Column("merchant_id", sa.String(length=64), nullable=False),
        sa.Column("product_item_id", sa.String(length=255), nullable=False),
        sa.Column("raw_product_item_id", sa.String(length=255), nullable=True),
        sa.Column("normalized_sku", sa.String(length=255), nullable=True),
        sa.Column("product_language", sa.String(length=128), nullable=False),
        sa.Column("raw_product_language", sa.String(length=128), nullable=True),
        sa.Column("product_feed_label", sa.String(length=64), nullable=False),
        sa.Column("raw_feed_label", sa.String(length=64), nullable=True),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("impressions", sa.BigInteger(), nullable=False),
        sa.Column("clicks", sa.BigInteger(), nullable=False),
        sa.Column("cost_micros", sa.BigInteger(), nullable=False),
        sa.Column("conversions", sa.Numeric(precision=14, scale=6), nullable=False),
        sa.Column("conversions_value", sa.Numeric(precision=14, scale=6), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "imported_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "impressions >= 0",
            name=op.f("ck_ads_product_daily_facts_ck_ads_prod_facts_impressions_nonneg"),
        ),
        sa.CheckConstraint(
            "clicks >= 0",
            name=op.f("ck_ads_product_daily_facts_ck_ads_prod_facts_clicks_nonneg"),
        ),
        sa.CheckConstraint(
            "cost_micros >= 0",
            name=op.f("ck_ads_product_daily_facts_ck_ads_prod_facts_cost_nonneg"),
        ),
        sa.CheckConstraint(
            "conversions >= 0",
            name=op.f("ck_ads_product_daily_facts_ck_ads_prod_facts_conversions_nonneg"),
        ),
        sa.CheckConstraint(
            "conversions_value >= 0",
            name=op.f("ck_ads_product_daily_facts_ck_ads_prod_facts_conv_val_nonneg"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["ads_accounts.id"],
            name=op.f("fk_ads_product_daily_facts_account_id_ads_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["last_import_run_id"],
            ["ads_import_runs.id"],
            name=op.f("fk_ads_product_daily_facts_last_import_run_id_ads_import_runs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ads_product_daily_facts")),
        sa.UniqueConstraint(
            "account_id",
            "report_definition",
            "report_date",
            "campaign_id",
            "merchant_id",
            "product_item_id",
            "product_language",
            "product_feed_label",
            name="uq_ads_product_daily_facts_grain",
        ),
    )
    op.create_index(
        op.f("ix_ads_product_daily_facts_account_id"),
        "ads_product_daily_facts",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        "ix_ads_product_facts_account_date",
        "ads_product_daily_facts",
        ["account_id", "report_date"],
        unique=False,
    )
    op.create_index(
        "ix_ads_product_facts_item_id",
        "ads_product_daily_facts",
        ["product_item_id"],
        unique=False,
    )
    op.create_index(
        "ix_ads_product_facts_norm_sku",
        "ads_product_daily_facts",
        ["normalized_sku"],
        unique=False,
    )


def downgrade() -> None:
    """Drop Google Ads tables cleanly."""
    op.drop_index("ix_ads_product_facts_norm_sku", table_name="ads_product_daily_facts")
    op.drop_index("ix_ads_product_facts_item_id", table_name="ads_product_daily_facts")
    op.drop_index("ix_ads_product_facts_account_date", table_name="ads_product_daily_facts")
    op.drop_index(
        op.f("ix_ads_product_daily_facts_account_id"), table_name="ads_product_daily_facts"
    )
    op.drop_table("ads_product_daily_facts")

    op.drop_index("ix_ads_campaign_facts_campaign_id", table_name="ads_campaign_daily_facts")
    op.drop_index("ix_ads_campaign_facts_account_date", table_name="ads_campaign_daily_facts")
    op.drop_index(
        op.f("ix_ads_campaign_daily_facts_account_id"), table_name="ads_campaign_daily_facts"
    )
    op.drop_table("ads_campaign_daily_facts")

    op.drop_index(op.f("ix_ads_import_runs_account_id"), table_name="ads_import_runs")
    op.drop_table("ads_import_runs")

    op.drop_index(op.f("ix_ads_accounts_customer_id"), table_name="ads_accounts")
    op.drop_table("ads_accounts")
