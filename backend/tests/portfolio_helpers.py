"""Helpers for portfolio API tests. Fictional data only."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fireplan.models import FxRate
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

Json = dict[str, Any]


async def post_ok(client: AsyncClient, url: str, body: Json, status: int = 201) -> Any:
    response = await client.post(url, json=body)
    assert response.status_code == status, response.text
    return response.json()


async def make_account(client: AsyncClient, **fields: Any) -> Json:
    body = {"name": "Test ISA", "wrapper": "isa", "provider": "Example Broker", **fields}
    result: Json = await post_ok(client, "/api/accounts", body)
    return result


async def make_instrument(client: AsyncClient, **fields: Any) -> Json:
    body = fields or {"catalogue_ticker": "VWRL"}
    result: Json = await post_ok(client, "/api/instruments", body)
    return result


async def add_tx(client: AsyncClient, account_id: str, **fields: Any) -> Json:
    body = {"trade_date": "2025-01-02", **fields}
    result: Json = await post_ok(client, f"/api/accounts/{account_id}/transactions", body)
    return result


async def seed_fx(
    sessionmaker: async_sessionmaker[AsyncSession],
    rates: dict[str, str],
    day: date = date(2024, 12, 31),
) -> None:
    """ECB-style rates (units per EUR) on `day`, carried forward by lookups."""
    async with sessionmaker() as db:
        db.add_all(FxRate(rate_date=day, currency=c, per_eur=Decimal(r)) for c, r in rates.items())
        await db.commit()
