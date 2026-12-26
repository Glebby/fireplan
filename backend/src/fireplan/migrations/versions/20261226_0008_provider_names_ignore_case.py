"""providers: names unique per household ignoring case (M4)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-26

The API already refuses names that differ only in case; this index backs that up when two
requests race. Duplicates under PostgreSQL's lower() are merged first (see `upgrade`).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 0007 grouped names with Python's lower(), which can disagree with PostgreSQL's for some
    # Unicode text, and names differing in case could be added while 0007 was the head. Merge
    # such duplicates first: the oldest provider stays and takes over the others' accounts.
    op.execute(
        """
        WITH ranked AS (
            SELECT id,
                   first_value(id) OVER (
                       PARTITION BY household_id, lower(name) ORDER BY created_at, id
                   ) AS keep_id
            FROM providers
        )
        UPDATE accounts SET provider_id = ranked.keep_id
        FROM ranked
        WHERE accounts.provider_id = ranked.id AND ranked.id <> ranked.keep_id
        """
    )
    op.execute(
        """
        DELETE FROM providers p
        USING providers keep
        WHERE keep.household_id = p.household_id
          AND lower(keep.name) = lower(p.name)
          AND (keep.created_at, keep.id) < (p.created_at, p.id)
        """
    )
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
