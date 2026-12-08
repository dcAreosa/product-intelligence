"""PostgreSQL repository for short-lived OIDC flows and opaque browser sessions."""

from __future__ import annotations

from datetime import datetime
from typing import Any, cast

from sqlalchemy import CursorResult, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from product_intelligence.domain.auth import AuthSessionRecord, OidcFlowRecord
from product_intelligence.infrastructure.db.models import AuthOidcFlowModel, AuthSessionModel


class SqlAlchemyAuthSessionRepository:
    """Narrow read/write repository for auth_oidc_flows and auth_sessions only."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def create_flow(self, flow: OidcFlowRecord) -> None:
        async with self._session_factory() as session, session.begin():
            session.add(
                AuthOidcFlowModel(
                    state_hash=flow.state_hash,
                    browser_binding_hash=flow.browser_binding_hash,
                    nonce_hash=flow.nonce_hash,
                    code_verifier=flow.code_verifier,
                    return_to=flow.return_to,
                    created_at=flow.created_at,
                    expires_at=flow.expires_at,
                    consumed_at=None,
                )
            )

    async def consume_flow_atomic(
        self,
        *,
        state_hash: str,
        browser_binding_hash: str,
        now: datetime,
    ) -> OidcFlowRecord | None:
        """Atomically consume a single-use, unexpired, browser-bound OIDC flow."""
        stmt = (
            update(AuthOidcFlowModel)
            .where(
                AuthOidcFlowModel.state_hash == state_hash,
                AuthOidcFlowModel.browser_binding_hash == browser_binding_hash,
                AuthOidcFlowModel.consumed_at.is_(None),
                AuthOidcFlowModel.expires_at > now,
            )
            .values(consumed_at=now)
            .returning(AuthOidcFlowModel)
        )
        async with self._session_factory() as session, session.begin():
            row = (await session.execute(stmt)).scalar_one_or_none()
            if row is None:
                return None
            return OidcFlowRecord(
                state_hash=row.state_hash,
                browser_binding_hash=row.browser_binding_hash,
                nonce_hash=row.nonce_hash,
                code_verifier=row.code_verifier,
                return_to=row.return_to,
                created_at=row.created_at,
                expires_at=row.expires_at,
                consumed_at=row.consumed_at,
            )

    async def create_session(self, session: AuthSessionRecord) -> None:
        async with self._session_factory() as db_session, db_session.begin():
            db_session.add(
                AuthSessionModel(
                    session_id_hash=session.session_id_hash,
                    principal_id=session.principal_id,
                    issuer=session.issuer,
                    display_name=session.display_name,
                    email=session.email,
                    created_at=session.created_at,
                    last_activity_at=session.last_activity_at,
                    idle_expires_at=session.idle_expires_at,
                    absolute_expires_at=session.absolute_expires_at,
                    revoked_at=session.revoked_at,
                    revoked_reason=session.revoked_reason,
                )
            )

    async def get_session_by_hash(self, session_id_hash: str) -> AuthSessionRecord | None:
        stmt = select(AuthSessionModel).where(AuthSessionModel.session_id_hash == session_id_hash)
        async with self._session_factory() as session:
            row = (await session.execute(stmt)).scalar_one_or_none()
            if row is None:
                return None
            return AuthSessionRecord(
                session_id_hash=row.session_id_hash,
                principal_id=row.principal_id,
                issuer=row.issuer,
                display_name=row.display_name,
                email=row.email,
                created_at=row.created_at,
                last_activity_at=row.last_activity_at,
                idle_expires_at=row.idle_expires_at,
                absolute_expires_at=row.absolute_expires_at,
                revoked_at=row.revoked_at,
                revoked_reason=row.revoked_reason,
            )

    async def touch_session(
        self,
        *,
        session_id_hash: str,
        last_activity_at: datetime,
        idle_expires_at: datetime,
    ) -> None:
        stmt = (
            update(AuthSessionModel)
            .where(
                AuthSessionModel.session_id_hash == session_id_hash,
                AuthSessionModel.revoked_at.is_(None),
            )
            .values(
                last_activity_at=last_activity_at,
                idle_expires_at=idle_expires_at,
            )
        )
        async with self._session_factory() as session, session.begin():
            await session.execute(stmt)

    async def revoke_session(
        self,
        *,
        session_id_hash: str,
        revoked_at: datetime,
        reason: str,
    ) -> bool:
        stmt = (
            update(AuthSessionModel)
            .where(
                AuthSessionModel.session_id_hash == session_id_hash,
                AuthSessionModel.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at, revoked_reason=reason)
        )
        async with self._session_factory() as session, session.begin():
            res = cast(CursorResult[Any], await session.execute(stmt))
            return bool(res.rowcount and res.rowcount > 0)

    async def revoke_principal_sessions(
        self,
        *,
        principal_id: str,
        revoked_at: datetime,
        reason: str,
    ) -> int:
        stmt = (
            update(AuthSessionModel)
            .where(
                AuthSessionModel.principal_id == principal_id,
                AuthSessionModel.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at, revoked_reason=reason)
        )
        async with self._session_factory() as session, session.begin():
            res = cast(CursorResult[Any], await session.execute(stmt))
            return int(res.rowcount or 0)

    async def purge_all_auth_state(self) -> tuple[int, int]:
        async with self._session_factory() as session, session.begin():
            r_sess = cast(CursorResult[Any], await session.execute(delete(AuthSessionModel)))
            r_flow = cast(CursorResult[Any], await session.execute(delete(AuthOidcFlowModel)))
            return int(r_sess.rowcount or 0), int(r_flow.rowcount or 0)

    async def cleanup_expired(self, *, now: datetime, max_rows: int = 500) -> tuple[int, int]:
        """Delete a bounded batch of expired/consumed flows and expired/revoked sessions."""
        async with self._session_factory() as session, session.begin():
            flow_ids = (
                (
                    await session.execute(
                        select(AuthOidcFlowModel.state_hash)
                        .where(
                            or_(
                                AuthOidcFlowModel.expires_at <= now,
                                AuthOidcFlowModel.consumed_at.is_not(None),
                            )
                        )
                        .limit(max_rows)
                    )
                )
                .scalars()
                .all()
            )
            deleted_flows = 0
            if flow_ids:
                r1 = cast(
                    CursorResult[Any],
                    await session.execute(
                        delete(AuthOidcFlowModel).where(AuthOidcFlowModel.state_hash.in_(flow_ids))
                    ),
                )
                deleted_flows = int(r1.rowcount or 0)

            sess_ids = (
                (
                    await session.execute(
                        select(AuthSessionModel.session_id_hash)
                        .where(
                            or_(
                                AuthSessionModel.absolute_expires_at <= now,
                                AuthSessionModel.idle_expires_at <= now,
                                AuthSessionModel.revoked_at.is_not(None),
                            )
                        )
                        .limit(max_rows)
                    )
                )
                .scalars()
                .all()
            )
            deleted_sessions = 0
            if sess_ids:
                r2 = cast(
                    CursorResult[Any],
                    await session.execute(
                        delete(AuthSessionModel).where(
                            AuthSessionModel.session_id_hash.in_(sess_ids)
                        )
                    ),
                )
                deleted_sessions = int(r2.rowcount or 0)
            return deleted_sessions, deleted_flows
