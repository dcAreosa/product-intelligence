"""Add reconciliation tables, product identifier fields, and run rejection count.

Revision ID: 0003_reconciliation
Revises: 0002_product_foundation
Create Date: 2026-11-14 21:35:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003_reconciliation"
down_revision: str | Sequence[str] | None = "0002_product_foundation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Extend source_products/ingestion_runs and create reconciliation tables."""
    op.add_column(
        "ingestion_runs",
        sa.Column(
            "records_rejected",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )

    op.add_column("source_products", sa.Column("gtin", sa.String(length=64), nullable=True))
    op.add_column("source_products", sa.Column("mpn", sa.String(length=128), nullable=True))
    op.add_column(
        "source_products",
        sa.Column("parent_external_id", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "source_products",
        sa.Column("variant_attributes", sa.JSON(), nullable=True),
    )
    op.create_index("ix_source_products_gtin", "source_products", ["gtin"], unique=False)
    op.create_index("ix_source_products_mpn", "source_products", ["mpn"], unique=False)

    op.create_table(
        "match_candidates",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("left_source_product_id", sa.Integer(), nullable=False),
        sa.Column("right_source_product_id", sa.Integer(), nullable=False),
        sa.Column("rule_name", sa.String(length=64), nullable=False),
        sa.Column("confidence_score", sa.Numeric(precision=4, scale=3), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "left_source_product_id < right_source_product_id",
            name=op.f("ck_match_candidates_ck_match_candidates_ordered_pair"),
        ),
        sa.ForeignKeyConstraint(
            ["left_source_product_id"],
            ["source_products.id"],
            name=op.f("fk_match_candidates_left_source_product_id_source_products"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["right_source_product_id"],
            ["source_products.id"],
            name=op.f("fk_match_candidates_right_source_product_id_source_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_match_candidates")),
        sa.UniqueConstraint(
            "left_source_product_id",
            "right_source_product_id",
            name="uq_match_candidates_pair",
        ),
    )
    op.create_index(
        "ix_match_candidates_status",
        "match_candidates",
        ["status"],
        unique=False,
    )

    op.create_table(
        "reconciliation_decisions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("candidate_id", sa.Integer(), nullable=True),
        sa.Column("source_product_id", sa.Integer(), nullable=True),
        sa.Column("target_canonical_product_id", sa.Integer(), nullable=True),
        sa.Column("previous_canonical_product_id", sa.Integer(), nullable=True),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("decided_by", sa.String(length=64), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["candidate_id"],
            ["match_candidates.id"],
            name=op.f("fk_reconciliation_decisions_candidate_id_match_candidates"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["previous_canonical_product_id"],
            ["canonical_products.id"],
            name=op.f(
                "fk_reconciliation_decisions_previous_canonical_product_id_canonical_products"
            ),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_product_id"],
            ["source_products.id"],
            name=op.f("fk_reconciliation_decisions_source_product_id_source_products"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["target_canonical_product_id"],
            ["canonical_products.id"],
            name=op.f("fk_reconciliation_decisions_target_canonical_product_id_canonical_products"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reconciliation_decisions")),
    )
    op.create_index(
        op.f("ix_reconciliation_decisions_candidate_id"),
        "reconciliation_decisions",
        ["candidate_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_reconciliation_decisions_source_product_id"),
        "reconciliation_decisions",
        ["source_product_id"],
        unique=False,
    )


def downgrade() -> None:
    """Revert reconciliation and observability schema changes."""
    op.drop_index(
        op.f("ix_reconciliation_decisions_source_product_id"),
        table_name="reconciliation_decisions",
    )
    op.drop_index(
        op.f("ix_reconciliation_decisions_candidate_id"),
        table_name="reconciliation_decisions",
    )
    op.drop_table("reconciliation_decisions")
    op.drop_index("ix_match_candidates_status", table_name="match_candidates")
    op.drop_table("match_candidates")
    op.drop_index("ix_source_products_mpn", table_name="source_products")
    op.drop_index("ix_source_products_gtin", table_name="source_products")
    op.drop_column("source_products", "variant_attributes")
    op.drop_column("source_products", "parent_external_id")
    op.drop_column("source_products", "mpn")
    op.drop_column("source_products", "gtin")
    op.drop_column("ingestion_runs", "records_rejected")
