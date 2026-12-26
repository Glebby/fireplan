"""accounts: broker account ID (M4, IBKR)

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-26

The broker's own account number (IBKR "U1234567"). Flex statements are routed to the account
with that ID, so it is unique per household.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("accounts", sa.Column("broker_account_id", sa.String(length=32), nullable=True))
    op.create_index(
        "uq_accounts_household_broker_account_id",
        "accounts",
        ["household_id", "broker_account_id"],
        unique=True,
        postgresql_where=sa.text("broker_account_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_accounts_household_broker_account_id", table_name="accounts")
    op.drop_column("accounts", "broker_account_id")
