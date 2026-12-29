"""add conversion_out and conversion_in transaction types

Revision ID: 0ce46eb228d4
Revises: 0010
Create Date: 2026-12-29

The enums are VARCHAR + CHECK (`str_enum`), which autogenerate doesn't compare, so the CHECK
constraint is replaced by hand.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0ce46eb228d4"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TX_TYPES_OLD = (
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
    "cash_adjustment",
)
_TX_TYPES_NEW = (*_TX_TYPES_OLD[:11], "conversion_out", "conversion_in", *_TX_TYPES_OLD[11:])


def _check(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _replace_check(table: str, name: str, column: str, values: Sequence[str]) -> None:
    op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")
    op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, _check(column, values))


def upgrade() -> None:
    _replace_check("transactions", "transaction_type", "type", _TX_TYPES_NEW)


def downgrade() -> None:
    op.execute("DELETE FROM transactions WHERE type IN ('conversion_out', 'conversion_in')")
    _replace_check("transactions", "transaction_type", "type", _TX_TYPES_OLD)
