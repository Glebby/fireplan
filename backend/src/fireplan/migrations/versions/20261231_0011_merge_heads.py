"""merge the execution-order and conversion heads

Revision ID: 0011
Revises: 0ce46eb228d4, 3074c852f501
Create Date: 2026-12-31 00:00:00
"""

from collections.abc import Sequence

revision: str = "0011"
down_revision: str | Sequence[str] | None = ("0ce46eb228d4", "3074c852f501")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
