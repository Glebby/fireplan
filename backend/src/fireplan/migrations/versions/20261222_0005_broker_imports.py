"""broker imports: cash adjustments, ignored import rows, longer import symbols (M4)

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-22

The enums are VARCHAR + CHECK (`str_enum`), which autogenerate doesn't compare, so the CHECK
constraints are replaced by hand.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TX_TYPES = (
    "buy",
    "sell",
    "dividend",
    "interest",
    "fee",
    "deposit",
    "withdrawal",
    "fx",
    "transfer_in",
    "transfer_out",
    "opening_position",
    "split",
)
_ROW_STATUSES = ("new", "duplicate", "unmapped", "error")


def _check(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _replace_check(table: str, name: str, column: str, values: Sequence[str]) -> None:
    op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")
    op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, _check(column, values))


def upgrade() -> None:
    _replace_check("transactions", "transaction_type", "type", (*_TX_TYPES, "cash_adjustment"))
    _replace_check("import_rows", "import_row_status", "status", (*_ROW_STATUSES, "ignored"))
    op.alter_column(
        "instrument_symbols",
        "symbol",
        existing_type=sa.String(length=60),
        type_=sa.String(length=200),
        existing_nullable=False,
    )


def downgrade() -> None:
    op.execute("DELETE FROM import_rows WHERE status = 'ignored'")
    op.execute("DELETE FROM transactions WHERE type = 'cash_adjustment'")
    op.execute("DELETE FROM instrument_symbols WHERE length(symbol) > 60")
    op.alter_column(
        "instrument_symbols",
        "symbol",
        existing_type=sa.String(length=200),
        type_=sa.String(length=60),
        existing_nullable=False,
    )
    _replace_check("import_rows", "import_row_status", "status", _ROW_STATUSES)
    _replace_check("transactions", "transaction_type", "type", _TX_TYPES)
