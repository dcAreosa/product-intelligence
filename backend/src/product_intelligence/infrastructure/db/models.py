from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from product_intelligence.infrastructure.db.base import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class SourceSystemModel(Base):
    """External product/analytics source system."""

    __tablename__ = "source_systems"
    __table_args__ = (
        CheckConstraint(
            "price_tax_basis IN ('tax_inclusive', 'tax_exclusive', 'unspecified', "
            "'uncertain_pending_reconciliation')",
            name="ck_source_systems_price_tax_basis",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    canonical_hosts: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list, server_default=text("'[]'::json")
    )
    local_hosts: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list, server_default=text("'[]'::json")
    )
    media_delivery_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    price_tax_basis: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="unspecified",
        server_default="unspecified",
    )
    price_tax_basis_provenance: Mapped[str | None] = mapped_column(String(255), nullable=True)
    price_tax_basis_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )


class CanonicalProductModel(Base):
    """Internal canonical product identity for future cross-source reconciliation."""

    __tablename__ = "canonical_products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    canonical_slug: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
    )


class IngestionRunModel(Base):
    """Audit and provenance record for each product ingestion attempt."""

    __tablename__ = "ingestion_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name="ck_ingestion_runs_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_system_id: Mapped[int] = mapped_column(
        ForeignKey("source_systems.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    fixture_name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    records_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_created: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_unchanged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_skipped: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    records_rejected: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    source_system: Mapped[SourceSystemModel] = relationship()


class SourceProductModel(Base):
    """Source-specific product snapshot keyed by (source_system_id, external_id)."""

    __tablename__ = "source_products"
    __table_args__ = (
        UniqueConstraint("source_system_id", "external_id", name="uq_source_products_source_ext"),
        Index("ix_source_products_sku", "sku"),
        Index("ix_source_products_gtin", "gtin"),
        Index("ix_source_products_mpn", "mpn"),
        Index("ix_source_products_dcatalogo_id", "dcatalogo_id"),
        Index("ix_source_products_language_code", "language_code"),
        Index("ix_source_products_is_active", "is_active"),
        Index("ix_source_products_status", "status"),
        Index("ix_source_products_stock_status", "stock_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_system_id: Mapped[int] = mapped_column(
        ForeignKey("source_systems.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    canonical_product_id: Mapped[int] = mapped_column(
        ForeignKey("canonical_products.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    last_imported_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ingestion_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    sku: Mapped[str | None] = mapped_column(String(128), nullable=True)
    gtin: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mpn: Mapped[str | None] = mapped_column(String(128), nullable=True)
    dcatalogo_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    parent_external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    variant_attributes: Mapped[dict[str, str] | None] = mapped_column(JSON, nullable=True)
    language_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    catalog_visibility: Mapped[str | None] = mapped_column(String(32), nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    short_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    product_type: Mapped[str] = mapped_column(String(32), nullable=False)
    price_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    regular_price_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    sale_price_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    stock_status: Mapped[str] = mapped_column(String(32), nullable=False)
    stock_quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    manage_stock: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    virtual: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    downloadable: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    attributes: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    category_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    permalink: Mapped[str | None] = mapped_column(String(512), nullable=True)
    primary_image_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    primary_thumbnail_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    primary_image_alt: Mapped[str | None] = mapped_column(String(255), nullable=True)
    primary_image_external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_modified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )

    source_system: Mapped[SourceSystemModel] = relationship()
    canonical_product: Mapped[CanonicalProductModel] = relationship()
    last_imported_run: Mapped[IngestionRunModel | None] = relationship()


class SourceProductIdentifierHistoryModel(Base):
    """Append-only audit trail of source product identifier transitions and conflicts."""

    __tablename__ = "source_product_identifier_history"
    __table_args__ = (
        CheckConstraint(
            "change_kind IN ('initial', 'sku_changed', 'sku_cleared', "
            "'case_changed', 'reactivated', 'deactivated', 'gtin_mpn_changed')",
            name="ck_sp_id_history_change_kind",
        ),
        CheckConstraint(
            "conflict_status IN ('none', 'reassignment_conflict', "
            "'multi_product_collision', 'sku_swap')",
            name="ck_sp_id_history_conflict_status",
        ),
        Index("ix_sp_id_history_source_system_id", "source_system_id"),
        Index("ix_sp_id_history_source_product_id", "source_product_id"),
        Index("ix_sp_id_history_source_sku", "source_system_id", "sku"),
        Index("ix_sp_id_history_sp_observed", "source_product_id", "observed_at", "id"),
        Index("ix_sp_id_history_ingestion_run_id", "ingestion_run_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_system_id: Mapped[int] = mapped_column(
        ForeignKey("source_systems.id", ondelete="RESTRICT"),
        nullable=False,
    )
    source_product_id: Mapped[int] = mapped_column(
        ForeignKey("source_products.id", ondelete="CASCADE"),
        nullable=False,
    )
    external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    sku: Mapped[str | None] = mapped_column(String(128), nullable=True)
    gtin: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mpn: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    change_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    conflict_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="none", server_default="none"
    )
    conflict_details: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    ingestion_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ingestion_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )

    source_system: Mapped[SourceSystemModel] = relationship()
    source_product: Mapped[SourceProductModel] = relationship()
    ingestion_run: Mapped[IngestionRunModel | None] = relationship()


class MatchCandidateModel(Base):
    """Proposed cross-source product equivalence with explainable evidence."""

    __tablename__ = "match_candidates"
    __table_args__ = (
        UniqueConstraint(
            "left_source_product_id",
            "right_source_product_id",
            name="uq_match_candidates_pair",
        ),
        CheckConstraint(
            "left_source_product_id < right_source_product_id",
            name="ck_match_candidates_ordered_pair",
        ),
        CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected', 'superseded')",
            name="ck_match_candidates_status",
        ),
        Index("ix_match_candidates_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    left_source_product_id: Mapped[int] = mapped_column(
        ForeignKey("source_products.id", ondelete="CASCADE"),
        nullable=False,
    )
    right_source_product_id: Mapped[int] = mapped_column(
        ForeignKey("source_products.id", ondelete="CASCADE"),
        nullable=False,
    )
    rule_name: Mapped[str] = mapped_column(String(64), nullable=False)
    confidence_score: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
    )

    left_source_product: Mapped[SourceProductModel] = relationship(
        foreign_keys=[left_source_product_id],
    )
    right_source_product: Mapped[SourceProductModel] = relationship(
        foreign_keys=[right_source_product_id],
    )


class ReconciliationDecisionModel(Base):
    """Audit log of explicit canonical merge, rejection, and split decisions."""

    __tablename__ = "reconciliation_decisions"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('accepted', 'rejected', 'reassigned')",
            name="ck_reconciliation_decisions_decision",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    candidate_id: Mapped[int | None] = mapped_column(
        ForeignKey("match_candidates.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    source_product_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_products.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    target_canonical_product_id: Mapped[int | None] = mapped_column(
        ForeignKey("canonical_products.id", ondelete="SET NULL"),
        nullable=True,
    )
    previous_canonical_product_id: Mapped[int | None] = mapped_column(
        ForeignKey("canonical_products.id", ondelete="SET NULL"),
        nullable=True,
    )
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by: Mapped[str] = mapped_column(String(64), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )


class AnalyticsPropertyModel(Base):
    """Configured GA4 property and its eligible catalog sources."""

    __tablename__ = "analytics_properties"
    __table_args__ = (
        CheckConstraint(
            "item_id_strategy IN ('external_id', 'sku', 'sku_then_external_id')",
            name="ck_analytics_properties_strategy",
        ),
        CheckConstraint(
            "source_kind IN ('synthetic', 'ga4_data_api')",
            name="ck_analytics_properties_source_kind",
        ),
        CheckConstraint(
            "lifecycle_status IN ('active', 'legacy')",
            name="ck_analytics_properties_lifecycle",
        ),
        Index(
            "uq_analytics_properties_ga4_property_id",
            "ga4_property_id",
            unique=True,
            postgresql_where=text("ga4_property_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    ga4_property_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    time_zone: Mapped[str] = mapped_column(String(64), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    eligible_source_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    item_id_strategy: Mapped[str] = mapped_column(String(32), nullable=False)
    source_kind: Mapped[str] = mapped_column(
        String(32), nullable=False, default="synthetic", server_default="synthetic"
    )
    lifecycle_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="active", server_default="active"
    )
    is_preferred: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    config_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
    )


class AnalyticsImportRunModel(Base):
    """Audit and quality-metadata record for each GA4 report import attempt."""

    __tablename__ = "analytics_import_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name="ck_analytics_import_runs_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(
        ForeignKey("analytics_properties.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    report_definition: Mapped[str] = mapped_column(String(64), nullable=False)
    fixture_name: Mapped[str] = mapped_column(String(255), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    date_start: Mapped[date] = mapped_column(Date, nullable=False)
    date_end: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    records_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_created: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_unchanged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_removed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quality_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    analytics_property: Mapped[AnalyticsPropertyModel] = relationship()


class Ga4ItemDailyFactModel(Base):
    """Normalized GA4 daily item observation at explicit unique reporting grain."""

    __tablename__ = "ga4_item_daily_facts"
    __table_args__ = (
        UniqueConstraint(
            "property_id",
            "report_definition",
            "report_date",
            "item_id",
            "normalized_item_variant",
            "currency_code",
            name="uq_ga4_item_daily_facts_grain",
        ),
        CheckConstraint("items_viewed >= 0", name="ck_ga4_facts_items_viewed_nonneg"),
        CheckConstraint("items_added_to_cart >= 0", name="ck_ga4_facts_items_atc_nonneg"),
        CheckConstraint("items_purchased >= 0", name="ck_ga4_facts_items_purchased_nonneg"),
        Index("ix_ga4_facts_prop_date", "property_id", "report_date"),
        Index("ix_ga4_facts_item_id", "item_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(
        ForeignKey("analytics_properties.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    last_import_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("analytics_import_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    report_definition: Mapped[str] = mapped_column(String(64), nullable=False)
    report_date: Mapped[date] = mapped_column(Date, nullable=False)
    item_id: Mapped[str] = mapped_column(String(255), nullable=False)
    item_variant: Mapped[str | None] = mapped_column(String(255), nullable=True)
    normalized_item_variant: Mapped[str] = mapped_column(String(255), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    items_viewed: Mapped[int] = mapped_column(Integer, nullable=False)
    items_added_to_cart: Mapped[int] = mapped_column(Integer, nullable=False)
    items_purchased: Mapped[int] = mapped_column(Integer, nullable=False)
    item_revenue: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )

    analytics_property: Mapped[AnalyticsPropertyModel] = relationship()
    last_import_run: Mapped[AnalyticsImportRunModel | None] = relationship()


class SourceProductUrlAliasModel(Base):
    """Verified URL alias mapping a normalized store path to a SourceProduct."""

    __tablename__ = "source_product_url_aliases"
    __table_args__ = (
        UniqueConstraint(
            "source_system_id",
            "normalized_path",
            "source_product_id",
            name="uq_source_product_url_aliases_key",
        ),
        CheckConstraint(
            "alias_type IN ('wpml_translation', 'wpml_display_fallback', "
            "'historical_redirect', 'canonical_alias')",
            name="ck_source_product_url_aliases_type",
        ),
        Index(
            "ix_source_product_url_aliases_lookup",
            "source_system_id",
            "normalized_path",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_system_id: Mapped[int] = mapped_column(
        ForeignKey("source_systems.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_product_id: Mapped[int] = mapped_column(
        ForeignKey("source_products.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    normalized_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    reference_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    language_code: Mapped[str] = mapped_column(String(16), nullable=False)
    alias_type: Mapped[str] = mapped_column(String(32), nullable=False)
    provenance: Mapped[str] = mapped_column(String(128), nullable=False)
    wpml_trid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    localized_post_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    localized_post_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    snapshot_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    verification_method: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
    )

    source_system: Mapped[SourceSystemModel] = relationship()
    source_product: Mapped[SourceProductModel] = relationship()


class LocalizationSyncRunModel(Base):
    """Audit record for repeatable multilingual localization snapshot runs."""

    __tablename__ = "localization_sync_runs"
    __table_args__ = (
        CheckConstraint(
            "snapshot_mode IN ('complete', 'partial')",
            name="ck_localization_sync_runs_mode",
        ),
        CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name="ck_localization_sync_runs_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_system_id: Mapped[int] = mapped_column(
        ForeignKey("source_systems.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    snapshot_id: Mapped[str] = mapped_column(String(128), nullable=False)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    snapshot_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    primary_validated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    primary_missing: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_created: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_unchanged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_deactivated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_conflicted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    source_system: Mapped[SourceSystemModel] = relationship()


class GscPropertyModel(Base):
    """Configured Google Search Console property and eligible catalog sources."""

    __tablename__ = "gsc_properties"
    __table_args__ = (
        CheckConstraint(
            "search_type IN ('web', 'image', 'video', 'news', 'discover', 'googleNews')",
            name="ck_gsc_properties_search_type",
        ),
        CheckConstraint(
            "source_kind IN ('synthetic', 'gsc_api')",
            name="ck_gsc_properties_source_kind",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    site_url: Mapped[str] = mapped_column(String(255), nullable=False)
    canonical_hosts: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    snapshot_hosts: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    eligible_source_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    search_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="web", server_default="web"
    )
    source_kind: Mapped[str] = mapped_column(
        String(32), nullable=False, default="gsc_api", server_default="gsc_api"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
    )


class GscImportRunModel(Base):
    """Audit and quality-metadata record for each GSC Search Analytics import attempt."""

    __tablename__ = "gsc_import_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name="ck_gsc_import_runs_status",
        ),
        CheckConstraint(
            "data_state IN ('final', 'all')",
            name="ck_gsc_import_runs_data_state",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    gsc_property_id: Mapped[int] = mapped_column(
        ForeignKey("gsc_properties.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    report_definition: Mapped[str] = mapped_column(String(64), nullable=False)
    fixture_name: Mapped[str] = mapped_column(String(255), nullable=False)
    date_start: Mapped[date] = mapped_column(Date, nullable=False)
    date_end: Mapped[date] = mapped_column(Date, nullable=False)
    search_type: Mapped[str] = mapped_column(String(32), nullable=False)
    data_state: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    records_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_created: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_unchanged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_removed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quality_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    gsc_property: Mapped[GscPropertyModel] = relationship()


class GscPageDailyFactModel(Base):
    """Normalized GSC daily page observation at explicit unique reporting grain."""

    __tablename__ = "gsc_page_daily_facts"
    __table_args__ = (
        UniqueConstraint(
            "gsc_property_id",
            "report_definition",
            "report_date",
            "search_type",
            "raw_page_url",
            name="uq_gsc_page_daily_facts_grain",
        ),
        CheckConstraint("clicks >= 0", name="ck_gsc_facts_clicks_nonneg"),
        CheckConstraint("impressions >= 0", name="ck_gsc_facts_impressions_nonneg"),
        Index("ix_gsc_facts_prop_date", "gsc_property_id", "report_date"),
        Index("ix_gsc_facts_normalized_path", "normalized_path"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    gsc_property_id: Mapped[int] = mapped_column(
        ForeignKey("gsc_properties.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    last_import_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("gsc_import_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    report_definition: Mapped[str] = mapped_column(String(64), nullable=False)
    report_date: Mapped[date] = mapped_column(Date, nullable=False)
    search_type: Mapped[str] = mapped_column(String(32), nullable=False)
    raw_page_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    normalized_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    clicks: Mapped[int] = mapped_column(Integer, nullable=False)
    impressions: Mapped[int] = mapped_column(Integer, nullable=False)
    reported_position: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    position_impressions_sum: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )

    gsc_property: Mapped[GscPropertyModel] = relationship()
    last_import_run: Mapped[GscImportRunModel | None] = relationship()


class SourceCategoryModel(Base):
    """Normalized source-scoped product category identity."""

    __tablename__ = "source_categories"
    __table_args__ = (
        UniqueConstraint(
            "source_system_id",
            "external_category_id",
            name="uq_source_categories_source_ext_id",
        ),
        Index("ix_source_categories_source_name", "source_system_id", "name"),
        Index("ix_source_categories_source_slug", "source_system_id", "slug"),
        Index(
            "ix_source_categories_source_parent",
            "source_system_id",
            "parent_external_category_id",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_system_id: Mapped[int] = mapped_column(
        ForeignKey("source_systems.id", ondelete="CASCADE"),
        nullable=False,
    )
    external_category_id: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str | None] = mapped_column(String(255), nullable=True)
    parent_external_category_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    hierarchy_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    is_authoritative_id: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
    )

    source_system: Mapped[SourceSystemModel] = relationship()


class SourceProductCategoryModel(Base):
    """Explicit assigned category membership linking source products to normalized categories."""

    __tablename__ = "source_product_categories"
    __table_args__ = (
        Index(
            "ix_source_product_categories_cat_prod",
            "source_category_id",
            "source_product_id",
        ),
    )

    source_product_id: Mapped[int] = mapped_column(
        ForeignKey("source_products.id", ondelete="CASCADE"),
        primary_key=True,
    )
    source_category_id: Mapped[int] = mapped_column(
        ForeignKey("source_categories.id", ondelete="CASCADE"),
        primary_key=True,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    is_primary: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )

    source_product: Mapped[SourceProductModel] = relationship()
    source_category: Mapped[SourceCategoryModel] = relationship()


class AdsAccountModel(Base):
    """Configured Google Ads customer account with source and currency isolation."""

    __tablename__ = "ads_accounts"
    __table_args__ = (
        CheckConstraint(
            "item_id_strategy IN ('sku')",
            name="ck_ads_accounts_strategy",
        ),
        CheckConstraint(
            "source_kind IN ('google_ads_api', 'synthetic')",
            name="ck_ads_accounts_source_kind",
        ),
        CheckConstraint(
            "lifecycle_status IN ('active', 'legacy')",
            name="ck_ads_accounts_lifecycle",
        ),
        UniqueConstraint("customer_id", name="uq_ads_accounts_customer_id"),
        Index("ix_ads_accounts_customer_id", "customer_id", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    customer_id: Mapped[str] = mapped_column(String(32), nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    time_zone: Mapped[str] = mapped_column(String(64), nullable=False)
    eligible_source_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    merchant_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    item_id_strategy: Mapped[str] = mapped_column(
        String(32), nullable=False, default="sku", server_default="sku"
    )
    source_kind: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="google_ads_api",
        server_default="google_ads_api",
    )
    lifecycle_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="active", server_default="active"
    )
    is_preferred: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    config_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )


class AdsImportRunModel(Base):
    """Audit, reconciliation, and quality-metadata log for Google Ads sync attempts."""

    __tablename__ = "ads_import_runs"
    __table_args__ = (
        CheckConstraint(
            "report_type IN ('campaign', 'product', 'all')",
            name="ck_ads_import_runs_report_type",
        ),
        CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name="ck_ads_import_runs_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("ads_accounts.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    report_type: Mapped[str] = mapped_column(String(32), nullable=False)
    report_definition: Mapped[str] = mapped_column(String(64), nullable=False)
    date_start: Mapped[date] = mapped_column(Date, nullable=False)
    date_end: Mapped[date] = mapped_column(Date, nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    records_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_created: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_unchanged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_removed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quality_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    ads_account: Mapped[AdsAccountModel] = relationship()


class AdsCampaignDailyFactModel(Base):
    """Authoritative campaign-level Google Ads daily observations."""

    __tablename__ = "ads_campaign_daily_facts"
    __table_args__ = (
        UniqueConstraint(
            "account_id",
            "report_definition",
            "report_date",
            "campaign_id",
            name="uq_ads_campaign_daily_facts_grain",
        ),
        CheckConstraint("impressions >= 0", name="ck_ads_camp_facts_impressions_nonneg"),
        CheckConstraint("clicks >= 0", name="ck_ads_camp_facts_clicks_nonneg"),
        CheckConstraint("cost_micros >= 0", name="ck_ads_camp_facts_cost_nonneg"),
        CheckConstraint("conversions >= 0", name="ck_ads_camp_facts_conversions_nonneg"),
        CheckConstraint("conversions_value >= 0", name="ck_ads_camp_facts_conv_val_nonneg"),
        Index("ix_ads_campaign_facts_account_date", "account_id", "report_date"),
        Index("ix_ads_campaign_facts_campaign_id", "campaign_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("ads_accounts.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    last_import_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ads_import_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    report_definition: Mapped[str] = mapped_column(String(64), nullable=False)
    report_date: Mapped[date] = mapped_column(Date, nullable=False)
    campaign_id: Mapped[str] = mapped_column(String(64), nullable=False)
    campaign_name: Mapped[str] = mapped_column(String(255), nullable=False)
    campaign_status: Mapped[str] = mapped_column(String(32), nullable=False)
    advertising_channel_type: Mapped[str] = mapped_column(String(64), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    impressions: Mapped[int] = mapped_column(BigInteger, nullable=False)
    clicks: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cost_micros: Mapped[int] = mapped_column(BigInteger, nullable=False)
    conversions: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)
    conversions_value: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    ads_account: Mapped[AdsAccountModel] = relationship()
    last_import_run: Mapped[AdsImportRunModel | None] = relationship()


class AdsProductDailyFactModel(Base):
    """Shopping-view product-level Google Ads daily observations with feed dimensions."""

    __tablename__ = "ads_product_daily_facts"
    __table_args__ = (
        UniqueConstraint(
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
        CheckConstraint("impressions >= 0", name="ck_ads_prod_facts_impressions_nonneg"),
        CheckConstraint("clicks >= 0", name="ck_ads_prod_facts_clicks_nonneg"),
        CheckConstraint("cost_micros >= 0", name="ck_ads_prod_facts_cost_nonneg"),
        CheckConstraint("conversions >= 0", name="ck_ads_prod_facts_conversions_nonneg"),
        CheckConstraint("conversions_value >= 0", name="ck_ads_prod_facts_conv_val_nonneg"),
        Index("ix_ads_product_facts_account_date", "account_id", "report_date"),
        Index("ix_ads_product_facts_norm_sku", "normalized_sku"),
        Index("ix_ads_product_facts_item_id", "product_item_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("ads_accounts.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    last_import_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ads_import_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    report_definition: Mapped[str] = mapped_column(String(64), nullable=False)
    report_date: Mapped[date] = mapped_column(Date, nullable=False)
    campaign_id: Mapped[str] = mapped_column(String(64), nullable=False)
    campaign_name: Mapped[str] = mapped_column(String(255), nullable=False)
    advertising_channel_type: Mapped[str] = mapped_column(String(64), nullable=False)
    merchant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    product_item_id: Mapped[str] = mapped_column(String(255), nullable=False)
    raw_product_item_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    normalized_sku: Mapped[str | None] = mapped_column(String(255), nullable=True)
    product_language: Mapped[str] = mapped_column(String(128), nullable=False)
    raw_product_language: Mapped[str | None] = mapped_column(String(128), nullable=True)
    product_feed_label: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_feed_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    impressions: Mapped[int] = mapped_column(BigInteger, nullable=False)
    clicks: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cost_micros: Mapped[int] = mapped_column(BigInteger, nullable=False)
    conversions: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)
    conversions_value: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    ads_account: Mapped[AdsAccountModel] = relationship()
    last_import_run: Mapped[AdsImportRunModel | None] = relationship()


class SyncDatasetStateModel(Base):
    """Durable synchronization policy, execution status, watermark, and derived coverage."""

    __tablename__ = "sync_dataset_states"
    __table_args__ = (
        UniqueConstraint(
            "dataset_kind",
            "target_code",
            name="uq_sync_dataset_states_kind_target",
        ),
        CheckConstraint(
            "dataset_kind IN ('woocommerce_products', 'woocommerce_metadata', "
            "'wpml_localization', 'gsc', 'ga4', 'ads')",
            name="ck_sync_dataset_states_kind",
        ),
        CheckConstraint(
            "last_attempted_status IS NULL OR last_attempted_status IN "
            "('succeeded', 'failed', 'aborted', 'cancelled', 'attention_required')",
            name="ck_sync_dataset_states_attempt_status",
        ),
        CheckConstraint(
            "consecutive_failures >= 0",
            name="ck_sync_dataset_states_failures_nonneg",
        ),
        Index("ix_sync_dataset_states_source", "source_code", "dataset_kind"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dataset_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    target_code: Mapped[str] = mapped_column(String(64), nullable=False)
    source_code: Mapped[str] = mapped_column(String(64), nullable=False)
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    schedule_policy: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict, server_default=text("'{}'::json")
    )
    managed_history_start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_attempted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_attempted_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_job_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_succeeded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_incremental_succeeded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_complete_reconciliation_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    watermark_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_requested_date_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_requested_date_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_completed_date_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_completed_date_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    max_observed_fact_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    derived_coverage_intervals: Mapped[list[dict[str, str]]] = mapped_column(
        JSON, nullable=False, default=list, server_default=text("'[]'::json")
    )
    next_scheduled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    state_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict, server_default=text("'{}'::json")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )


class SyncJobModel(Base):
    """PostgreSQL-backed synchronization job queue with lease fencing and timing evidence."""

    __tablename__ = "sync_jobs"
    __table_args__ = (
        CheckConstraint(
            "dataset_kind IN ('woocommerce_products', 'woocommerce_metadata', "
            "'wpml_localization', 'gsc', 'ga4', 'ads')",
            name="ck_sync_jobs_kind",
        ),
        CheckConstraint(
            "mode IN ('incremental', 'complete', 'rolling', 'backfill', "
            "'gap_recovery', 'metadata', 'tax_reconcile')",
            name="ck_sync_jobs_mode",
        ),
        CheckConstraint(
            "trigger_kind IN ('scheduled', 'manual', 'chained', 'cli')",
            name="ck_sync_jobs_trigger_kind",
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled', 'abandoned')",
            name="ck_sync_jobs_status",
        ),
        CheckConstraint("attempt >= 0", name="ck_sync_jobs_attempt_nonneg"),
        CheckConstraint("max_attempts >= 1", name="ck_sync_jobs_max_attempts_pos"),
        Index(
            "uq_sync_jobs_running_target",
            "dataset_kind",
            "target_code",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
        Index("ix_sync_jobs_status_available", "status", "available_at"),
        Index("ix_sync_jobs_source_kind_created", "source_code", "dataset_kind", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dataset_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    target_code: Mapped[str] = mapped_column(String(64), nullable=False)
    source_code: Mapped[str] = mapped_column(String(64), nullable=False)
    mode: Mapped[str] = mapped_column(String(32), nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict, server_default=text("'{}'::json")
    )
    trigger_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    triggered_by_principal_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="queued", server_default="queued"
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default="3"
    )
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[Decimal | None] = mapped_column(Numeric(10, 3), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_summary: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict, server_default=text("'{}'::json")
    )
    native_run_refs: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list, server_default=text("'[]'::json")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )


class SyncWorkerRuntimeModel(Base):
    """Lightweight durable runtime heartbeat per worker process (upserted in place)."""

    __tablename__ = "sync_worker_runtime"
    __table_args__ = (
        CheckConstraint(
            "status IN ('idle', 'executing', 'stopped')",
            name="ck_sync_worker_runtime_status",
        ),
        Index("ix_sync_worker_runtime_last_heartbeat_at", "last_heartbeat_at"),
    )

    worker_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scheduler_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    current_job_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("sync_jobs.id", ondelete="SET NULL"),
        nullable=True,
    )
    app_revision: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )


class AuthOidcFlowModel(Base):
    """Short-lived single-use OIDC authorization flow state bound to initiating browser."""

    __tablename__ = "auth_oidc_flows"
    __table_args__ = (Index("ix_auth_oidc_flows_expires_at", "expires_at"),)

    state_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    browser_binding_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    nonce_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    code_verifier: Mapped[str] = mapped_column(String(128), nullable=False)
    return_to: Mapped[str] = mapped_column(String(512), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuthSessionModel(Base):
    """Server-side opaque browser session stored strictly by SHA-256 hash (no raw OIDC tokens)."""

    __tablename__ = "auth_sessions"
    __table_args__ = (
        Index("ix_auth_sessions_principal_id", "principal_id"),
        Index("ix_auth_sessions_absolute_expires_at", "absolute_expires_at"),
    )

    session_id_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    principal_id: Mapped[str] = mapped_column(String(128), nullable=False)
    issuer: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    idle_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
