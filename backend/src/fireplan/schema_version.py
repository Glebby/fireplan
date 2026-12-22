"""Is the database schema at the code's latest migration? Checked at start-up and by /readyz,
so running new code against an un-migrated database fails loudly instead of on some write."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession


@lru_cache
def head_revisions() -> frozenset[str]:
    from alembic.script import ScriptDirectory

    from fireplan.cli import _alembic_config

    return frozenset(ScriptDirectory.from_config(_alembic_config()).get_heads())


@dataclass(frozen=True)
class SchemaStatus:
    current: str | None
    heads: frozenset[str]

    @property
    def up_to_date(self) -> bool:
        return self.current in self.heads

    def message(self) -> str:
        expected = ", ".join(sorted(self.heads))
        return (
            f"database schema is at {self.current or 'no revision'}, the code expects {expected}; "
            "run `fireplan migrate` (or `alembic -c backend/alembic.ini upgrade head`)"
        )


async def schema_status(db: AsyncSession | AsyncConnection) -> SchemaStatus:
    exists = await db.scalar(text("SELECT to_regclass('alembic_version') IS NOT NULL"))
    current = await db.scalar(text("SELECT version_num FROM alembic_version")) if exists else None
    return SchemaStatus(current, head_revisions())
