"""IBKR Flex sync: import batch origin (upload or sync) and sync holds

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-31

Issue #13: a staged batch fetched by the sync is flagged for review in the app, and rows of
discarded sync imports hold later syncs for review.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "import_batches",
        sa.Column(
            "origin",
            sa.Enum(
                "upload",
                "sync",
                name="import_origin",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            server_default="upload",
            nullable=False,
        ),
    )
    op.create_table(
        "sync_holds",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_sync_holds_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name=op.f("fk_sync_holds_household_id_households"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("account_id", "key_hash", name=op.f("pk_sync_holds")),
    )
    op.create_index(
        op.f("ix_sync_holds_household_id"), "sync_holds", ["household_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_sync_holds_household_id"), table_name="sync_holds")
    op.drop_table("sync_holds")
    op.drop_column("import_batches", "origin")
