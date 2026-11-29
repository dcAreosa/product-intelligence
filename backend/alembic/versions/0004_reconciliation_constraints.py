"""Add status and decision CHECK constraints for ingestion and reconciliation.

Revision ID: 0004_reconciliation_checks
Revises: 0003_reconciliation
Create Date: 2026-11-14 21:55:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0004_reconciliation_checks"
down_revision: str | Sequence[str] | None = "0003_reconciliation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Enforce valid status and decision values at the database layer."""
    op.create_check_constraint(
        "ck_ingestion_runs_status",
        "ingestion_runs",
        "status IN ('running', 'succeeded', 'failed')",
    )
    op.create_check_constraint(
        "ck_match_candidates_status",
        "match_candidates",
        "status IN ('pending', 'accepted', 'rejected', 'superseded')",
    )
    op.create_check_constraint(
        "ck_reconciliation_decisions_decision",
        "reconciliation_decisions",
        "decision IN ('accepted', 'rejected', 'reassigned')",
    )


def downgrade() -> None:
    """Drop status and decision CHECK constraints."""
    op.drop_constraint(
        "ck_reconciliation_decisions_decision",
        "reconciliation_decisions",
        type_="check",
    )
    op.drop_constraint(
        "ck_match_candidates_status",
        "match_candidates",
        type_="check",
    )
    op.drop_constraint(
        "ck_ingestion_runs_status",
        "ingestion_runs",
        type_="check",
    )
