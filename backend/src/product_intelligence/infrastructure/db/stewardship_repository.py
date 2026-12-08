from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from product_intelligence.domain.policies import DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS
from product_intelligence.domain.stewardship import (
    IntraStoreDuplicateMember,
    LocalizedAliasEvidence,
    SourceSystemIdentityMetadata,
    StewardshipQueryRepository,
    extract_translation_map_languages,
    normalize_intra_store_identifier,
)
from product_intelligence.infrastructure.db.models import (
    MatchCandidateModel,
    ReconciliationDecisionModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.session import open_readonly_session


class SqlAlchemyStewardshipQueryRepository(StewardshipQueryRepository):
    """Read-only SQLAlchemy adapter for intra-store catalogue identity diagnostics."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        statement_timeout_ms: int = DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS,
    ) -> None:
        self._session_factory = session_factory
        self._statement_timeout_ms = statement_timeout_ms

    async def get_source_metadata(self, source_code: str) -> SourceSystemIdentityMetadata | None:
        """Fetch source system metadata and total product count for one store."""
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            src = (
                await session.execute(
                    select(SourceSystemModel).where(SourceSystemModel.code == source_code)
                )
            ).scalar_one_or_none()
            if src is None:
                return None
            total = int(
                (
                    await session.execute(
                        select(func.count(SourceProductModel.id)).where(
                            SourceProductModel.source_system_id == src.id
                        )
                    )
                ).scalar_one()
            )
            return SourceSystemIdentityMetadata(
                source_id=src.id,
                source_code=src.code,
                source_name=src.name,
                total_source_products=total,
            )

    async def list_intra_store_duplicate_groups(
        self,
        *,
        source_code: str,
    ) -> tuple[
        tuple[tuple[str, tuple[IntraStoreDuplicateMember, ...]], ...],
        tuple[tuple[str, tuple[IntraStoreDuplicateMember, ...]], ...],
    ]:
        """Return SQL-grouped (duplicate_sku_groups, duplicate_dcatalogo_id_groups)."""
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            src = (
                await session.execute(
                    select(SourceSystemModel).where(SourceSystemModel.code == source_code)
                )
            ).scalar_one_or_none()
            if src is None:
                return (), ()

            norm_sku_expr = func.upper(func.trim(SourceProductModel.sku))
            dup_sku_keys = [
                str(r[0])
                for r in (
                    await session.execute(
                        select(norm_sku_expr.label("k"))
                        .where(
                            SourceProductModel.source_system_id == src.id,
                            SourceProductModel.sku.is_not(None),
                            func.trim(SourceProductModel.sku) != "",
                        )
                        .group_by(norm_sku_expr)
                        .having(func.count(SourceProductModel.id) > 1)
                        .order_by(norm_sku_expr.asc())
                    )
                ).all()
            ]

            norm_dcat_expr = func.upper(func.trim(SourceProductModel.dcatalogo_id))
            dup_dcat_keys = [
                str(r[0])
                for r in (
                    await session.execute(
                        select(norm_dcat_expr.label("k"))
                        .where(
                            SourceProductModel.source_system_id == src.id,
                            SourceProductModel.dcatalogo_id.is_not(None),
                            func.trim(SourceProductModel.dcatalogo_id) != "",
                        )
                        .group_by(norm_dcat_expr)
                        .having(func.count(SourceProductModel.id) > 1)
                        .order_by(norm_dcat_expr.asc())
                    )
                ).all()
            ]

            if not dup_sku_keys and not dup_dcat_keys:
                return (), ()

            match_predicates: list[ColumnElement[bool]] = []
            if dup_sku_keys:
                match_predicates.append(norm_sku_expr.in_(dup_sku_keys))
            if dup_dcat_keys:
                match_predicates.append(norm_dcat_expr.in_(dup_dcat_keys))

            member_rows = (
                await session.execute(
                    select(
                        SourceProductModel.id,
                        SourceProductModel.canonical_product_id,
                        SourceProductModel.external_id,
                        SourceProductModel.sku,
                        SourceProductModel.dcatalogo_id,
                        SourceProductModel.title,
                        SourceProductModel.primary_thumbnail_url,
                        SourceProductModel.status,
                        SourceProductModel.stock_status,
                        SourceProductModel.stock_quantity,
                        SourceProductModel.is_active,
                        SourceProductModel.language_code,
                        SourceProductModel.permalink,
                        SourceProductModel.raw_payload["translations"].label("translations"),
                    )
                    .where(
                        SourceProductModel.source_system_id == src.id,
                        or_(*match_predicates),
                    )
                    .order_by(SourceProductModel.id.asc())
                )
            ).all()

            member_ids = [int(r.id) for r in member_rows]
            aliases_by_sp: dict[int, list[LocalizedAliasEvidence]] = {}
            if member_ids:
                alias_rows = (
                    await session.execute(
                        select(
                            SourceProductUrlAliasModel.source_product_id,
                            SourceProductUrlAliasModel.language_code,
                            SourceProductUrlAliasModel.normalized_path,
                            SourceProductUrlAliasModel.alias_type,
                        )
                        .where(
                            SourceProductUrlAliasModel.source_product_id.in_(member_ids),
                            SourceProductUrlAliasModel.is_active.is_(True),
                        )
                        .order_by(
                            SourceProductUrlAliasModel.source_product_id.asc(),
                            SourceProductUrlAliasModel.language_code.asc(),
                            SourceProductUrlAliasModel.normalized_path.asc(),
                        )
                    )
                ).all()
                for a_row in alias_rows:
                    aliases_by_sp.setdefault(int(a_row.source_product_id), []).append(
                        LocalizedAliasEvidence(
                            language_code=str(a_row.language_code),
                            normalized_path=str(a_row.normalized_path),
                            alias_type=str(a_row.alias_type),
                        )
                    )

            decision_counts: dict[int, int] = {}
            if member_ids:
                # Count direct decisions and candidate-linked decisions involving each member
                direct_rows = (
                    await session.execute(
                        select(
                            ReconciliationDecisionModel.source_product_id,
                            func.count(ReconciliationDecisionModel.id),
                        )
                        .where(ReconciliationDecisionModel.source_product_id.in_(member_ids))
                        .group_by(ReconciliationDecisionModel.source_product_id)
                    )
                ).all()
                for sp_id, cnt in direct_rows:
                    if sp_id is not None:
                        decision_counts[int(sp_id)] = decision_counts.get(int(sp_id), 0) + int(cnt)

                cand_rows = (
                    await session.execute(
                        select(
                            MatchCandidateModel.left_source_product_id,
                            MatchCandidateModel.right_source_product_id,
                            func.count(ReconciliationDecisionModel.id),
                        )
                        .join(
                            MatchCandidateModel,
                            ReconciliationDecisionModel.candidate_id == MatchCandidateModel.id,
                        )
                        .where(
                            or_(
                                MatchCandidateModel.left_source_product_id.in_(member_ids),
                                MatchCandidateModel.right_source_product_id.in_(member_ids),
                            ),
                            ReconciliationDecisionModel.source_product_id.is_(None),
                        )
                        .group_by(
                            MatchCandidateModel.left_source_product_id,
                            MatchCandidateModel.right_source_product_id,
                        )
                    )
                ).all()
                member_id_set = set(member_ids)
                for left_id, right_id, cnt in cand_rows:
                    if int(left_id) in member_id_set:
                        decision_counts[int(left_id)] = decision_counts.get(int(left_id), 0) + int(
                            cnt
                        )
                    if int(right_id) in member_id_set:
                        decision_counts[int(right_id)] = decision_counts.get(
                            int(right_id), 0
                        ) + int(cnt)

            sku_buckets: dict[str, list[IntraStoreDuplicateMember]] = {}
            dcat_buckets: dict[str, list[IntraStoreDuplicateMember]] = {}
            dup_sku_set = set(dup_sku_keys)
            dup_dcat_set = set(dup_dcat_keys)

            for r in member_rows:
                sp_id = int(r.id)
                aliases = tuple(aliases_by_sp.get(sp_id, ()))
                langs = extract_translation_map_languages(r.translations)
                member = IntraStoreDuplicateMember(
                    source_product_id=sp_id,
                    canonical_product_id=int(r.canonical_product_id),
                    external_id=str(r.external_id),
                    sku=str(r.sku) if r.sku is not None else None,
                    dcatalogo_id=str(r.dcatalogo_id) if r.dcatalogo_id is not None else None,
                    title=str(r.title),
                    primary_thumbnail_url=(
                        str(r.primary_thumbnail_url)
                        if r.primary_thumbnail_url is not None
                        else None
                    ),
                    status=str(r.status),
                    stock_status=str(r.stock_status),
                    stock_quantity=int(r.stock_quantity) if r.stock_quantity is not None else None,
                    is_active=bool(r.is_active),
                    language_code=str(r.language_code) if r.language_code is not None else None,
                    permalink=str(r.permalink) if r.permalink is not None else None,
                    active_alias_count=len(aliases),
                    localized_aliases=aliases,
                    translation_map_languages=langs,
                    translation_map_size=len(langs),
                    reconciliation_decision_count=decision_counts.get(sp_id, 0),
                )
                norm_sku = normalize_intra_store_identifier(member.sku)
                if norm_sku is not None and norm_sku in dup_sku_set:
                    sku_buckets.setdefault(norm_sku, []).append(member)
                norm_dcat = normalize_intra_store_identifier(member.dcatalogo_id)
                if norm_dcat is not None and norm_dcat in dup_dcat_set:
                    dcat_buckets.setdefault(norm_dcat, []).append(member)

            sku_groups = tuple(
                (key, tuple(sku_buckets[key]))
                for key in dup_sku_keys
                if len(sku_buckets.get(key, ())) > 1
            )
            dcat_groups = tuple(
                (key, tuple(dcat_buckets[key]))
                for key in dup_dcat_keys
                if len(dcat_buckets.get(key, ())) > 1
            )
            return sku_groups, dcat_groups
