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
    # Names differing only in case could be added while 0007 was the head (and early 0007
    # builds grouped names with Python's lower(), which can disagree with PostgreSQL's). Merge
    # such duplicates first. The provider kept is the one with an integration, else the oldest;
    # it takes over the others' accounts. Duplicates with different integrations (or with
    # integration credentials on a provider that would go) need a person to choose.
    conflicts = (
        op.get_bind()
        .execute(
            sa.text(
                """
                SELECT count(*) FROM (
                    SELECT household_id, lower(name)
                    FROM providers
                    GROUP BY household_id, lower(name)
                    HAVING count(*) > 1
                       AND (count(DISTINCT integration) FILTER (WHERE integration <> 'none') > 1
                            OR count(credentials_encrypted) > 1)
                ) AS groups
                """
            )
        )
        .scalar_one()
    )
    if conflicts:
        raise RuntimeError(
            f"{conflicts} provider names differ only in case but have different integrations "
            "or credentials. Rename or delete one of each pair in Settings > Providers on the "
            "previous version, then upgrade again."
        )
    op.execute(
        """
        WITH ranked AS (
            SELECT id,
                   first_value(id) OVER (
                       PARTITION BY household_id, lower(name)
                       ORDER BY integration = 'none', credentials_encrypted IS NULL, created_at, id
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
        WITH ranked AS (
            SELECT id,
                   row_number() OVER (
                       PARTITION BY household_id, lower(name)
                       ORDER BY integration = 'none', credentials_encrypted IS NULL, created_at, id
                   ) AS n
            FROM providers
        )
        DELETE FROM providers p USING ranked WHERE p.id = ranked.id AND ranked.n > 1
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
