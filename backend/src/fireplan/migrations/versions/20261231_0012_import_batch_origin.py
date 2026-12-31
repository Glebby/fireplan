"""import batches: origin (upload or IBKR Flex sync)

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-31

Issue #13: a staged batch fetched by the sync is flagged for review in the app.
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


def downgrade() -> None:
    op.drop_column("import_batches", "origin")
