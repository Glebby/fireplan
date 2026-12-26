"""providers: per-household providers table replaces free-text accounts.provider (M4)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-23

See ADR 0008. Each household's distinct provider names (compared trimmed, case-insensitively)
become providers, linked to their accounts. Names of the built-in brokers get their integration.
"""

import re
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Normalised names (lower case, letters and digits) of the built-in brokers, as in
# `fireplan.portfolio.providers` when this migration was written.
_INTEGRATIONS = {
    "ajbell": "ajbell",
    "ajbellyouinvest": "ajbell",
    "ajbellinvest": "ajbell",
    "hargreaveslansdown": "hl",
    "hl": "hl",
    "interactivebrokers": "ibkr",
    "interactivebrokersuk": "ibkr",
    "ibkr": "ibkr",
    "ib": "ibkr",
}


def upgrade() -> None:
    op.create_table(
        "providers",
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "integration",
            sa.Enum(
                "none",
                "ajbell",
                "hl",
                "ibkr",
                name="provider_integration",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            server_default="none",
            nullable=False,
        ),
        sa.Column("credentials_encrypted", sa.Text(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name=op.f("fk_providers_household_id_households"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_providers")),
        sa.UniqueConstraint("household_id", "name", name=op.f("uq_providers_household_id_name")),
    )
    op.create_index(op.f("ix_providers_household_id"), "providers", ["household_id"], unique=False)
    op.add_column("accounts", sa.Column("provider_id", sa.Uuid(), nullable=True))
    op.create_index(op.f("ix_accounts_provider_id"), "accounts", ["provider_id"], unique=False)
    op.create_foreign_key(
        op.f("fk_accounts_provider_id_providers"), "accounts", "providers", ["provider_id"], ["id"]
    )

    conn = op.get_bind()
    # Names are grouped by PostgreSQL's lower(), as the API and the unique index (0008) compare
    # them; Python's lower() can disagree for some Unicode text.
    rows = conn.execute(
        sa.text(
            "SELECT id, household_id, btrim(provider), lower(btrim(provider)) FROM accounts "
            "WHERE provider IS NOT NULL AND btrim(provider) <> '' ORDER BY created_at, id"
        )
    ).all()
    created: dict[tuple[uuid.UUID, str], uuid.UUID] = {}
    for account_id, household_id, name, lowered in rows:
        key = (household_id, lowered)
        if key not in created:
            created[key] = uuid.uuid4()
            conn.execute(
                sa.text(
                    "INSERT INTO providers (id, household_id, name, integration) "
                    "VALUES (:id, :household_id, :name, :integration)"
                ),
                {
                    "id": created[key],
                    "household_id": household_id,
                    "name": name,
                    "integration": _INTEGRATIONS.get(
                        re.sub(r"[^a-z0-9]", "", name.lower()), "none"
                    ),
                },
            )
        conn.execute(
            sa.text("UPDATE accounts SET provider_id = :pid WHERE id = :id"),
            {"pid": created[key], "id": account_id},
        )

    op.drop_column("accounts", "provider")


def downgrade() -> None:
    op.add_column(
        "accounts",
        sa.Column("provider", sa.VARCHAR(length=120), autoincrement=False, nullable=True),
    )
    op.execute(
        "UPDATE accounts SET provider = providers.name FROM providers "
        "WHERE providers.id = accounts.provider_id"
    )
    op.drop_constraint(op.f("fk_accounts_provider_id_providers"), "accounts", type_="foreignkey")
    op.drop_index(op.f("ix_accounts_provider_id"), table_name="accounts")
    op.drop_column("accounts", "provider_id")
    op.drop_index(op.f("ix_providers_household_id"), table_name="providers")
    op.drop_table("providers")
