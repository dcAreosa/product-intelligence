"""Add append-only product identifier history and per-store host config columns.

Revision ID: 0013_id_hist_and_hosts
Revises: 0012_google_ads_analytics
Create Date: 2026-11-25 17:00:00.000000

"""

from collections.abc import Sequence
from urllib.parse import urlparse

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0013_id_hist_and_hosts"
down_revision: str | Sequence[str] | None = "0012_google_ads_analytics"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _is_local_snapshot_host(host: str) -> bool:
    return host == "localhost" or host.endswith(".ddev.site") or host.endswith(".test")


def upgrade() -> None:
    """Add source host configuration columns and append-only identifier history table."""
    op.add_column(
        "source_systems",
        sa.Column(
            "canonical_hosts",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'::json"),
        ),
    )
    op.add_column(
        "source_systems",
        sa.Column(
            "local_hosts",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'::json"),
        ),
    )

    op.create_table(
        "source_product_identifier_history",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source_system_id", sa.Integer(), nullable=False),
        sa.Column("source_product_id", sa.Integer(), nullable=False),
        sa.Column("external_id", sa.String(length=128), nullable=False),
        sa.Column("sku", sa.String(length=128), nullable=True),
        sa.Column("gtin", sa.String(length=64), nullable=True),
        sa.Column("mpn", sa.String(length=128), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("change_kind", sa.String(length=32), nullable=False),
        sa.Column(
            "conflict_status",
            sa.String(length=32),
            nullable=False,
            server_default="none",
        ),
        sa.Column("conflict_details", sa.JSON(), nullable=True),
        sa.Column("ingestion_run_id", sa.Integer(), nullable=True),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.CheckConstraint(
            "change_kind IN ('initial', 'sku_changed', 'sku_cleared', "
            "'case_changed', 'reactivated', 'deactivated', 'gtin_mpn_changed')",
            name=op.f("ck_sp_id_history_change_kind"),
        ),
        sa.CheckConstraint(
            "conflict_status IN ('none', 'reassignment_conflict', "
            "'multi_product_collision', 'sku_swap')",
            name=op.f("ck_sp_id_history_conflict_status"),
        ),
        sa.ForeignKeyConstraint(
            ["ingestion_run_id"],
            ["ingestion_runs.id"],
            name=op.f("fk_sp_id_history_ingestion_run_id_ingestion_runs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_product_id"],
            ["source_products.id"],
            name=op.f("fk_sp_id_history_source_product_id_source_products"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_system_id"],
            ["source_systems.id"],
            name=op.f("fk_sp_id_history_source_system_id_source_systems"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_product_identifier_history")),
    )
    op.create_index(
        "ix_sp_id_history_source_system_id",
        "source_product_identifier_history",
        ["source_system_id"],
        unique=False,
    )
    op.create_index(
        "ix_sp_id_history_source_product_id",
        "source_product_identifier_history",
        ["source_product_id"],
        unique=False,
    )
    op.create_index(
        "ix_sp_id_history_source_sku",
        "source_product_identifier_history",
        ["source_system_id", "sku"],
        unique=False,
    )
    op.create_index(
        "ix_sp_id_history_sp_observed",
        "source_product_identifier_history",
        ["source_product_id", "observed_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_sp_id_history_ingestion_run_id",
        "source_product_identifier_history",
        ["ingestion_run_id"],
        unique=False,
    )

    # Backfill initial identifier history baseline for pre-existing source products
    # without fabricating temporal validity bounds.
    op.execute(
        sa.text(
            """
            INSERT INTO source_product_identifier_history (
                source_system_id,
                source_product_id,
                external_id,
                sku,
                gtin,
                mpn,
                is_active,
                change_kind,
                conflict_status,
                conflict_details,
                ingestion_run_id,
                observed_at
            )
            SELECT
                sp.source_system_id,
                sp.id,
                sp.external_id,
                sp.sku,
                sp.gtin,
                sp.mpn,
                sp.is_active,
                'initial',
                'none',
                NULL,
                sp.last_imported_run_id,
                COALESCE(sp.first_seen_at, NOW())
            FROM source_products sp
            WHERE NOT EXISTS (
                SELECT 1
                FROM source_product_identifier_history h
                WHERE h.source_product_id = sp.id
            )
            """
        )
    )

    # Backfill store canonical_hosts and local_hosts from registered GSC properties
    # and observed product permalink hostnames (no hardcoded store codes).
    bind = op.get_bind()
    source_systems_tbl = sa.table(
        "source_systems",
        sa.column("id", sa.Integer()),
        sa.column("code", sa.String()),
        sa.column("canonical_hosts", sa.JSON()),
        sa.column("local_hosts", sa.JSON()),
    )
    gsc_properties_tbl = sa.table(
        "gsc_properties",
        sa.column("eligible_source_codes", sa.JSON()),
        sa.column("canonical_hosts", sa.JSON()),
        sa.column("snapshot_hosts", sa.JSON()),
    )
    source_products_tbl = sa.table(
        "source_products",
        sa.column("source_system_id", sa.Integer()),
        sa.column("permalink", sa.String()),
    )

    src_rows = bind.execute(sa.select(source_systems_tbl.c.id, source_systems_tbl.c.code)).all()
    gsc_rows = bind.execute(
        sa.select(
            gsc_properties_tbl.c.eligible_source_codes,
            gsc_properties_tbl.c.canonical_hosts,
            gsc_properties_tbl.c.snapshot_hosts,
        )
    ).all()
    permalink_rows = bind.execute(
        sa.select(
            source_products_tbl.c.source_system_id,
            source_products_tbl.c.permalink,
        )
        .where(source_products_tbl.c.permalink.is_not(None))
        .distinct()
    ).all()

    canonical_by_src: dict[int, set[str]] = {int(r.id): set() for r in src_rows}
    local_by_src: dict[int, set[str]] = {int(r.id): set() for r in src_rows}
    code_to_id = {str(r.code): int(r.id) for r in src_rows}

    for gsc_row in gsc_rows:
        codes = [str(c) for c in (gsc_row.eligible_source_codes or [])]
        canon = [str(h).strip().lower() for h in (gsc_row.canonical_hosts or []) if str(h).strip()]
        snap = [str(h).strip().lower() for h in (gsc_row.snapshot_hosts or []) if str(h).strip()]
        for code in codes:
            src_id = code_to_id.get(code)
            if src_id is None:
                continue
            for host in canon:
                if _is_local_snapshot_host(host):
                    local_by_src[src_id].add(host)
                else:
                    canonical_by_src[src_id].add(host)
            for host in snap:
                local_by_src[src_id].add(host)

    for src_id_raw, permalink in permalink_rows:
        if not permalink:
            continue
        parsed = urlparse(str(permalink).strip())
        host = (parsed.hostname or "").lower()
        if not host:
            continue
        src_id = int(src_id_raw)
        if _is_local_snapshot_host(host):
            local_by_src.setdefault(src_id, set()).add(host)
        else:
            canonical_by_src.setdefault(src_id, set()).add(host)

    for src_id in canonical_by_src:
        c_list = sorted(canonical_by_src[src_id])
        l_list = sorted(local_by_src[src_id])
        if c_list or l_list:
            bind.execute(
                sa.update(source_systems_tbl)
                .where(source_systems_tbl.c.id == src_id)
                .values(canonical_hosts=c_list, local_hosts=l_list)
            )


def downgrade() -> None:
    """Drop append-only identifier history table and source host columns."""
    op.drop_index(
        "ix_sp_id_history_ingestion_run_id", table_name="source_product_identifier_history"
    )
    op.drop_index("ix_sp_id_history_sp_observed", table_name="source_product_identifier_history")
    op.drop_index("ix_sp_id_history_source_sku", table_name="source_product_identifier_history")
    op.drop_index(
        "ix_sp_id_history_source_product_id", table_name="source_product_identifier_history"
    )
    op.drop_index(
        "ix_sp_id_history_source_system_id", table_name="source_product_identifier_history"
    )
    op.drop_table("source_product_identifier_history")
    op.drop_column("source_systems", "local_hosts")
    op.drop_column("source_systems", "canonical_hosts")
