"""Household JSON export and import (#43). Fictional data only."""

from __future__ import annotations

import json
import re
import uuid
from datetime import date
from typing import Any

from fastapi import FastAPI
from fireplan.auth.deps import SESSION_COOKIE
from fireplan.demo import seed_demo
from fireplan.models import Base
from fireplan.repositories.transfer import DATA_MODELS
from fireplan.transfer.format import SKIPPED_TABLES
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .conftest import JobRunner, LoginAs, create_foreign_household, login_on, make_client
from .portfolio_helpers import make_account, post_ok
from .test_ibkr import EXPORT, upload_xml
from .test_ibkr_sync import QUERY, TOKEN
from .test_import_files import EARLY, LATE, upload_files

DEMO = "demo@example.com"
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def canonical(doc: Any) -> Any:
    """The export with `exported_at` dropped and every id replaced by its order of appearance
    (in values and in keys), so exports of the same data from two households compare equal."""
    seen: dict[str, str] = {}

    def label(text: str) -> str:
        return seen.setdefault(text, f"id{len(seen)}")

    def walk(value: Any) -> Any:
        if isinstance(value, str):
            return label(value) if UUID.match(value) else value
        if isinstance(value, list):
            return [walk(v) for v in value]
        if isinstance(value, dict):
            return {(label(k) if UUID.match(k) else k): walk(v) for k, v in value.items()}
        return value

    doc = dict(doc)
    doc.pop("exported_at")
    return walk(doc)


async def _export(client: AsyncClient) -> dict[str, Any]:
    response = await client.get("/api/household/export")
    assert response.status_code == 200, response.text
    assert response.headers["content-disposition"].startswith(
        'attachment; filename="fireplan-household-'
    )
    doc: dict[str, Any] = response.json()
    return doc


async def _import(client: AsyncClient, content: bytes, code: int = 201) -> Any:
    response = await client.post(
        "/api/household/import", files={"file": ("export.json", content, "application/json")}
    )
    assert response.status_code == code, response.text
    return response.json()


async def _empty_household(app: FastAPI) -> AsyncClient:
    _, _, token = await create_foreign_household(app.state.sessionmaker)
    other = make_client(app)
    other.cookies.set(SESSION_COOKIE, token)
    return other


def test_every_household_table_is_exported_or_skipped() -> None:
    exported = {m.__tablename__ for m in DATA_MODELS}
    owned = {t.name for t in Base.metadata.tables.values() if "household_id" in t.c}
    assert owned - exported - set(SKIPPED_TABLES) == set()
    assert exported & set(SKIPPED_TABLES) == set()


async def test_round_trip(
    app: FastAPI, client: AsyncClient, db: async_sessionmaker[AsyncSession], jobs: JobRunner
) -> None:
    async with db() as session:
        await seed_demo(session, email=DEMO, today=date(2026, 6, 30))
        await session.commit()
    await login_on(app, client, DEMO)

    # Beyond the demo: a tagged account, an IBKR provider with credentials, a committed
    # two-file import, a staged IBKR import, and a pinned scenario.
    tag = await post_ok(client, "/api/tags", {"name": "Export test"})
    provider = await post_ok(
        client, "/api/providers", {"name": "Interactive Brokers", "integration": "ibkr"}
    )
    creds = await client.put(
        f"/api/providers/{provider['id']}/credentials", json={"token": TOKEN, "query_id": QUERY}
    )
    assert creds.status_code == 200, creds.text
    csv_account = await make_account(client, name="CSV account", tag_ids=[tag["id"]])
    preview = await upload_files(client, csv_account["id"], ("2024.csv", EARLY), ("2025.csv", LATE))
    await post_ok(client, f"/api/imports/{preview['batch']['id']}/commit", {}, 200)
    ibkr = await make_account(
        client,
        name="IBKR",
        wrapper="gia",
        provider_id=provider["id"],
        broker_account_id="U9990001",
    )
    await upload_xml(client, ibkr["id"], EXPORT)
    scenario = await post_ok(client, "/api/planner/scenarios", {"name": "Pinned", "params": {}})
    await post_ok(client, f"/api/planner/scenarios/{scenario['id']}/pin", {}, 200)

    first = await _export(client)
    text = json.dumps(first)
    # No secrets: neither the token nor the encrypted blob's field.
    assert TOKEN not in text and QUERY not in text and "credentials" not in text
    assert first["format_version"] == 1
    assert len(first["import_batches"]) == 2
    assert all(f["content_base64"] for b in first["import_batches"] for f in b["files"])

    other = await _empty_household(app)
    summary = await _import(other, json.dumps(first).encode())
    assert summary["accounts"] == len(first["accounts"])
    assert summary["transactions"] == len(first["transactions"])
    assert summary["needs_credentials"] == ["Interactive Brokers"]

    second = await _export(other)
    assert canonical(second) == canonical(first)
    # New ids throughout.
    assert {a["id"] for a in first["accounts"]}.isdisjoint(a["id"] for a in second["accounts"])

    # After the revalue, both households are worth the same.
    await jobs.run_pending()
    mine = (await client.get("/api/portfolio/summary")).json()
    theirs = (await other.get("/api/portfolio/summary")).json()
    assert theirs["total_base"] == mine["total_base"]
    # The imported IBKR provider has no credentials.
    [ib] = [p for p in (await other.get("/api/providers")).json() if p["integration"] == "ibkr"]
    assert ib["has_credentials"] is False
    # Dedupe hashes were recomputed for the new ids: the same CSV finds only duplicates.
    [csv] = [a for a in (await other.get("/api/accounts")).json() if a["name"] == "CSV account"]
    again = await upload_files(other, csv["id"], ("2025.csv", LATE))
    assert {r["status"] for r in again["rows"]} == {"duplicate"}
    await other.aclose()


async def test_import_refusals(app: FastAPI, client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    await make_account(client)
    good = await _export(client)

    # This household has data.
    conflict = await _import(client, json.dumps(good).encode(), code=409)
    assert "already has data" in conflict["detail"]

    other = await _empty_household(app)

    def variant(**changes: Any) -> bytes:
        return json.dumps({**good, **changes}).encode()

    bad: list[tuple[bytes, str]] = [
        (b"not json", "isn't valid JSON"),
        (b"[]", "isn't a fireplan household export"),
        (variant(format="something"), "isn't a fireplan household export"),
        (variant(format_version=2), "Unsupported format version 2"),
        (variant(accounts=[{**good["accounts"][0], "currency": "pounds"}]), "accounts.0.currency"),
        (variant(accounts=[{**good["accounts"][0], "extra": 1}]), "accounts.0.extra"),
        (variant(exported_at="2026-01-01T00:00:00"), "exported_at"),  # no time zone
        (
            variant(
                accounts=[{**good["accounts"][0], "owner_person_id": good["accounts"][0]["id"]}]
            ),
            "refers to a person that isn't in the file",
        ),
        (
            variant(accounts=[good["accounts"][0], {**good["accounts"][0]}]),
            "Two accounts have the same id",
        ),
    ]
    for content, message in bad:
        response = await _import(other, content, code=422)
        assert message in response["detail"], (message, response["detail"])

    # A database constraint the checks don't repeat (unique broker account ids): 422, not 500.
    twins = [
        {**good["accounts"][0], "id": str(uuid.uuid4()), "broker_account_id": "U1"}
        for _ in range(2)
    ]
    response = await _import(other, variant(accounts=twins), code=422)
    assert "contradicts itself" in response["detail"]

    # Nothing was written by the refused imports.
    assert (await other.get("/api/accounts")).json() == []
    await _import(other, json.dumps(good).encode())
    await other.aclose()


async def test_export_and_import_are_admin_only(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    await post_ok(client, "/api/invitations", {"email": "bob@example.com"})
    await login_as(client, "bob@example.com")
    assert (await client.get("/api/household/export")).status_code == 403
    response = await client.post(
        "/api/household/import", files={"file": ("x.json", b"{}", "application/json")}
    )
    assert response.status_code == 403


async def test_export_and_import_are_isolated(
    app: FastAPI, client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    await make_account(client, name="Mine")
    mine = await _export(client)

    other = await _empty_household(app)
    theirs = await _export(other)
    assert theirs["accounts"] == [] and theirs["household"]["name"] == "Other household"

    await _import(other, json.dumps(mine).encode())
    # Importing into the other household left mine alone.
    assert canonical(await _export(client)) == canonical(mine)
    assert [a["name"] for a in (await other.get("/api/accounts")).json()] == ["Mine"]
    await other.aclose()
