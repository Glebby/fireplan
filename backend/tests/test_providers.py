"""Providers (ADR 0008): per-household table, built-in brokers, account links. Fictional data."""

from __future__ import annotations

from fireplan.models import ProviderIntegration
from fireplan.portfolio import brokers
from fireplan.portfolio.importing import ImportSource
from fireplan.portfolio.providers import match_builtin
from httpx import AsyncClient

from .conftest import LoginAs
from .portfolio_helpers import make_account, post_ok


async def test_builtin_list_is_the_integrated_brokers(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    builtin = (await client.get("/api/providers/builtin")).json()
    assert [(b["name"], b["integration"]) for b in builtin] == [
        ("AJ Bell", "ajbell"),
        ("Hargreaves Lansdown", "hl"),
        ("Interactive Brokers", "ibkr"),
    ]
    assert (await client.get("/api/providers")).json() == []


async def test_provider_crud_and_account_link(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    hl = await post_ok(
        client, "/api/providers", {"name": "Hargreaves Lansdown", "integration": "hl"}
    )
    custom = await post_ok(client, "/api/providers", {"name": "  Example Pensions  "})
    assert (custom["name"], custom["integration"], custom["accounts"]) == (
        "Example Pensions",
        "none",
        0,
    )
    # Names are unique per household, ignoring case.
    dup = await client.post("/api/providers", json={"name": "example pensions"})
    assert dup.status_code == 409

    account = await make_account(client, provider_id=hl["id"])
    assert account["provider"] == {
        "id": hl["id"],
        "name": "Hargreaves Lansdown",
        "integration": "hl",
    }
    listed = {p["name"]: p["accounts"] for p in (await client.get("/api/providers")).json()}
    assert listed == {"Example Pensions": 0, "Hargreaves Lansdown": 1}

    # Renames and integration changes show on the account.
    renamed = await client.patch(
        f"/api/providers/{hl['id']}", json={"name": "HL", "integration": "none"}
    )
    assert renamed.status_code == 200 and renamed.json()["accounts"] == 1
    fetched = (await client.get(f"/api/accounts/{account['id']}")).json()
    assert fetched["provider"]["name"] == "HL" and fetched["provider"]["integration"] == "none"
    clash = await client.patch(f"/api/providers/{hl['id']}", json={"name": "Example Pensions"})
    assert clash.status_code == 409

    # A provider in use can't be deleted; move the account first.
    assert (await client.delete(f"/api/providers/{hl['id']}")).status_code == 409
    moved = await client.patch(f"/api/accounts/{account['id']}", json={"provider_id": custom["id"]})
    assert moved.json()["provider"]["name"] == "Example Pensions"
    cleared = await client.patch(f"/api/accounts/{account['id']}", json={"provider_id": None})
    assert cleared.json()["provider"] is None
    assert (await client.delete(f"/api/providers/{hl['id']}")).status_code == 204
    assert (await client.delete(f"/api/providers/{hl['id']}")).status_code == 404

    unknown = await client.patch(f"/api/accounts/{account['id']}", json={"provider_id": hl["id"]})
    assert unknown.status_code == 422


def test_builtin_name_matching() -> None:
    assert match_builtin("aj-bell") is not None
    ibkr = match_builtin("IBKR")
    assert ibkr is not None and ibkr.integration is ProviderIntegration.IBKR
    hl = match_builtin("Hargreaves  Lansdown")
    assert hl is not None and hl.integration is ProviderIntegration.HL
    assert match_builtin("Example Broker") is None


def test_detection_tries_the_accounts_broker_first() -> None:
    order = list(brokers._candidates(None, ProviderIntegration.HL))
    assert order[:2] == [ImportSource.HL, ImportSource.HL_PORTFOLIO]
    assert set(order) == set(brokers.FORMATS)
    assert list(brokers._candidates(None, None)) == list(brokers.FORMATS)
    assert list(brokers._candidates(ImportSource.AJBELL, ProviderIntegration.HL)) == [
        ImportSource.AJBELL
    ]
