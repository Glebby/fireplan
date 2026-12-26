"""providers: names unique per household ignoring case (M4)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-26

The API already refuses names that differ only in case; this index backs that up when two
requests race. Migration 0007 grouped existing names case-insensitively, so no duplicates exist.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(op.f("uq_providers_household_id_name"), "providers", type_="unique")
    op.create_index(
        "uq_providers_household_lower_name",
        "providers",
        ["household_id", sa.text("lower(name)")],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_providers_household_lower_name", table_name="providers")
    op.create_unique_constraint(
        op.f("uq_providers_household_id_name"), "providers", ["household_id", "name"]
    )
