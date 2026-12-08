"""Add lightweight persistent sync_worker_runtime observability table.

Revision ID: 0017_sync_worker_runtime
Revises: 0016_sync_state_and_jobs
Create Date: 2026-12-03 16:50:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0017_sync_worker_runtime"
down_revision = "0016_sync_state_and_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sync_worker_runtime",
        sa.Column("worker_id", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "scheduler_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("current_job_id", sa.Integer(), nullable=True),
        sa.Column("app_revision", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('idle', 'executing', 'stopped')",
            name="ck_sync_worker_runtime_status",
        ),
        sa.ForeignKeyConstraint(
            ["current_job_id"],
            ["sync_jobs.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("worker_id"),
    )
    op.create_index(
        "ix_sync_worker_runtime_last_heartbeat_at",
        "sync_worker_runtime",
        ["last_heartbeat_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_sync_worker_runtime_last_heartbeat_at", table_name="sync_worker_runtime")
    op.drop_table("sync_worker_runtime")
