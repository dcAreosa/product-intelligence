"""Publication-level execution ownership fencing inside PostgreSQL write transactions."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from product_intelligence.domain.sync import (
    SyncExecutionFence,
    SyncFenceViolationError,
)


async def verify_execution_fence(
    session: AsyncSession,
    fence: SyncExecutionFence | None,
) -> None:
    """Verify inside an active DB write transaction that the caller still owns the job lease.

    If ownership has transferred (lease expired, reclaimed, or job cancelled/completed),
    raises ``SyncFenceViolationError`` so the enclosing SQLAlchemy transaction rolls back
    all staged product/fact/run/watermark writes atomically.
    """
    if fence is None:
        return
    row = (
        await session.execute(
            text(
                """
                SELECT id
                FROM sync_jobs
                WHERE id = :job_id
                  AND status = 'running'
                  AND lease_token = :lease_token
                  AND lease_expires_at IS NOT NULL
                  AND lease_expires_at > NOW()
                FOR UPDATE
                """
            ),
            {"job_id": fence.job_id, "lease_token": fence.lease_token},
        )
    ).first()
    if row is None:
        raise SyncFenceViolationError(
            f"Execution lease fence rejected for sync_job #{fence.job_id}: "
            "job is no longer running with the presented active lease token."
        )
