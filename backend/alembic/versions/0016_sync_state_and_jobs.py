"""Add durable sync_dataset_states, sync_jobs, and uncertain_pending_reconciliation tax basis.

Revision ID: 0016_sync_state_and_jobs
Revises: 0015_cat_hier_price_tax
Create Date: 2026-12-03 12:50:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0016_sync_state_and_jobs"
down_revision: str | Sequence[str] | None = "0015_cat_hier_price_tax"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create sync_dataset_states and sync_jobs, and expand price_tax_basis check constraint."""
    op.drop_constraint("ck_source_systems_price_tax_basis", "source_systems", type_="check")
    op.create_check_constraint(
        "ck_source_systems_price_tax_basis",
        "source_systems",
        "price_tax_basis IN ('tax_inclusive', 'tax_exclusive', 'unspecified', "
        "'uncertain_pending_reconciliation')",
    )

    op.create_table(
        "sync_dataset_states",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("dataset_kind", sa.String(length=32), nullable=False),
        sa.Column("target_code", sa.String(length=64), nullable=False),
        sa.Column("source_code", sa.String(length=64), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "schedule_policy",
            sa.JSON(),
            server_default=sa.text("'{}'::json"),
            nullable=False,
        ),
        sa.Column("managed_history_start_date", sa.Date(), nullable=True),
        sa.Column("last_attempted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempted_status", sa.String(length=32), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("last_error_summary", sa.Text(), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_job_id", sa.Integer(), nullable=True),
        sa.Column("last_succeeded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_incremental_succeeded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_complete_reconciliation_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("watermark_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_requested_date_start", sa.Date(), nullable=True),
        sa.Column("last_requested_date_end", sa.Date(), nullable=True),
        sa.Column("last_completed_date_start", sa.Date(), nullable=True),
        sa.Column("last_completed_date_end", sa.Date(), nullable=True),
        sa.Column("max_observed_fact_date", sa.Date(), nullable=True),
        sa.Column(
            "derived_coverage_intervals",
            sa.JSON(),
            server_default=sa.text("'[]'::json"),
            nullable=False,
        ),
        sa.Column("next_scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "state_metadata",
            sa.JSON(),
            server_default=sa.text("'{}'::json"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "dataset_kind IN ('woocommerce_products', 'woocommerce_metadata', "
            "'wpml_localization', 'gsc', 'ga4', 'ads')",
            name="ck_sync_dataset_states_kind",
        ),
        sa.CheckConstraint(
            "last_attempted_status IS NULL OR last_attempted_status IN "
            "('succeeded', 'failed', 'aborted', 'cancelled', 'attention_required')",
            name="ck_sync_dataset_states_attempt_status",
        ),
        sa.CheckConstraint(
            "consecutive_failures >= 0",
            name="ck_sync_dataset_states_failures_nonneg",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "dataset_kind",
            "target_code",
            name="uq_sync_dataset_states_kind_target",
        ),
    )
    op.create_index(
        "ix_sync_dataset_states_source",
        "sync_dataset_states",
        ["source_code", "dataset_kind"],
        unique=False,
    )

    op.create_table(
        "sync_jobs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("dataset_kind", sa.String(length=32), nullable=False),
        sa.Column("target_code", sa.String(length=64), nullable=False),
        sa.Column("source_code", sa.String(length=64), nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False),
        sa.Column(
            "params",
            sa.JSON(),
            server_default=sa.text("'{}'::json"),
            nullable=False,
        ),
        sa.Column("trigger_kind", sa.String(length=32), nullable=False),
        sa.Column("triggered_by_principal_id", sa.String(length=128), nullable=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), server_default="queued", nullable=False),
        sa.Column("priority", sa.Integer(), server_default="0", nullable=False),
        sa.Column("attempt", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="3", nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("worker_id", sa.String(length=128), nullable=True),
        sa.Column("lease_token", sa.String(length=64), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_seconds", sa.Numeric(precision=10, scale=3), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column(
            "result_summary",
            sa.JSON(),
            server_default=sa.text("'{}'::json"),
            nullable=False,
        ),
        sa.Column(
            "native_run_refs",
            sa.JSON(),
            server_default=sa.text("'[]'::json"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "dataset_kind IN ('woocommerce_products', 'woocommerce_metadata', "
            "'wpml_localization', 'gsc', 'ga4', 'ads')",
            name="ck_sync_jobs_kind",
        ),
        sa.CheckConstraint(
            "mode IN ('incremental', 'complete', 'rolling', 'backfill', "
            "'gap_recovery', 'metadata', 'tax_reconcile')",
            name="ck_sync_jobs_mode",
        ),
        sa.CheckConstraint(
            "trigger_kind IN ('scheduled', 'manual', 'chained', 'cli')",
            name="ck_sync_jobs_trigger_kind",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled', 'abandoned')",
            name="ck_sync_jobs_status",
        ),
        sa.CheckConstraint("attempt >= 0", name="ck_sync_jobs_attempt_nonneg"),
        sa.CheckConstraint("max_attempts >= 1", name="ck_sync_jobs_max_attempts_pos"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_sync_jobs_running_target",
        "sync_jobs",
        ["dataset_kind", "target_code"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_index(
        "ix_sync_jobs_status_available",
        "sync_jobs",
        ["status", "available_at"],
        unique=False,
    )
    op.create_index(
        "ix_sync_jobs_source_kind_created",
        "sync_jobs",
        ["source_code", "dataset_kind", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    """Drop sync_jobs and sync_dataset_states, and restore original price_tax_basis check."""
    op.drop_index("ix_sync_jobs_source_kind_created", table_name="sync_jobs")
    op.drop_index("ix_sync_jobs_status_available", table_name="sync_jobs")
    op.drop_index("uq_sync_jobs_running_target", table_name="sync_jobs")
    op.drop_table("sync_jobs")

    op.drop_index("ix_sync_dataset_states_source", table_name="sync_dataset_states")
    op.drop_table("sync_dataset_states")

    op.drop_constraint("ck_source_systems_price_tax_basis", "source_systems", type_="check")
    op.create_check_constraint(
        "ck_source_systems_price_tax_basis",
        "source_systems",
        "price_tax_basis IN ('tax_inclusive', 'tax_exclusive', 'unspecified')",
    )
