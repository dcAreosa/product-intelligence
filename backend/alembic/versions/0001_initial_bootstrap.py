"""Initial bootstrap baseline revision.

Revision ID: 0001_initial_bootstrap
Revises:
Create Date: 2026-11-14 00:00:00.000000

"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "0001_initial_bootstrap"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Initialize Alembic version tracking without speculative business tables."""
    pass


def downgrade() -> None:
    """Revert initial bootstrap revision."""
    pass
