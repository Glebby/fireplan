from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fireplan.auth.deps import SESSION_COOKIE
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .conftest import LoginAs, RecordingQueue, create_foreign_household, make_client
from .portfolio_helpers import make_account, make_instrument

# Fictional broker export: UK dates, £ amounts with thousands separators, unsigned amounts.
CSV = (
    "Date,Type,ISIN,Symbol,Name,Quantity,Price,Amount,Currency,Reference\n"
    '02/01/2025,Deposit,,,,,,"£5,000.00",GBP,R1\n'
    '03/01/2025,Buy,IE00B3RBWM25,VWRL,Vanguard FTSE All-World,10,100.50,"1,005.00",GBP,R2\n'
    "03/01/2025,Buy,,MYSTERY,Mystery plc,5,2,10,GBP,R3\n"
    "10/01/2025,Dividend,IE00B3RBWM25,VWRL,,,,3.21,GBP,R4\n"
    "12/01/2025,Bogus,,,,,,1,GBP,R5\n"
).encode()


async def upload(
    client: AsyncClient, account_id: str, content: bytes, options: str | None = None
) -> Any:
    data = {"account_id": account_id}
    if options:
        data["options"] = options
    response = await client.post(
        "/api/imports", data=data, files={"file": ("export.csv", content, "text/csv")}
    )
    assert response.status_code == 201, response.text
    return response.json()


def statuses(preview: dict[str, Any]) -> list[str]:
    return [r["status"] for r in preview["rows"]]


async def test_stage_map_commit_reimport_and_undo(
    client: AsyncClient, login_as: LoginAs, app: FastAPI
) -> None:
    await login_as(client)
    account = await make_account(client)
    preview = await upload(client, account["id"], CSV)
    batch_id = preview["batch"]["id"]
    assert preview["mapping"]["external_id"] == "Reference"
    assert preview["missing_fields"] == []
    assert statuses(preview) == ["new", "unmapped", "unmapped", "unmapped", "error"]
    assert preview["rows"][4]["message"] == "unknown transaction type 'Bogus'"
    assert [(u["key"], u["rows"]) for u in preview["unmapped"]] == [
        ("IE00B3RBWM25", 2),
        ("MYSTERY", 1),
    ]
    buy = preview["rows"][1]["data"]
    assert (buy["trade_date"], buy["quantity"], buy["amount"]) == ("2025-01-03", "10", "-1005")

    # Both would be created by default (an ISIN; a name nothing resembles). Create the ISIN's
    # catalogue instrument only, and map the symbol-only one by hand.
    assert [u["create_default"] for u in preview["unmapped"]] == [True, True]
    preview = (
        await client.post(f"/api/imports/{batch_id}/instruments", json={"keys": ["IE00B3RBWM25"]})
    ).json()
    assert statuses(preview) == ["new", "new", "unmapped", "new", "error"]
    mystery = await make_instrument(client, name="Mystery plc", currency="GBP")
    preview = (
        await client.post(
            f"/api/imports/{batch_id}/mappings",
            json={"key": "MYSTERY", "instrument_id": mystery["id"]},
        )
    ).json()
    assert statuses(preview) == ["new", "new", "new", "new", "error"]

    # Errors block the commit unless explicitly skipped.
    url = f"/api/imports/{batch_id}/commit"
    assert (await client.post(url, json={})).status_code == 409
    queue: RecordingQueue = app.state.job_queue
    queue.calls.clear()
    committed = (await client.post(url, json={"skip_invalid": True})).json()
    assert committed["created"] == 4
    assert committed["batch"]["status"] == "committed"
    assert committed["batch"]["transactions"] == 4
    assert queue.tasks() == ["refresh"]  # prices (with new instruments' history), revaluation

    holdings = (
        await client.get(f"/api/accounts/{account['id']}/holdings", params={"as_of": "2025-02-01"})
    ).json()
    assert sorted(h["quantity"] for h in holdings["holdings"]) == ["10", "5"]
    assert holdings["cash"][0]["amount"] == "3988.21"  # 5000 - 1005 - 10 + 3.21

    # Re-importing the same file finds duplicates; the MYSTERY mapping is remembered.
    again = await upload(client, account["id"], CSV)
    assert statuses(again) == ["duplicate"] * 4 + ["error"]
    assert (
        await client.post(
            f"/api/imports/{again['batch']['id']}/commit", json={"skip_invalid": True}
        )
    ).json()["created"] == 0

    # Committed imports can't be discarded or re-committed, only undone.
    assert (await client.delete(f"/api/imports/{batch_id}")).status_code == 409
    assert (await client.post(url, json={"skip_invalid": True})).status_code == 409
    undone = (await client.post(f"/api/imports/{batch_id}/undo")).json()
    assert (undone["status"], undone["transactions"]) == ("undone", 0)
    txs = (await client.get(f"/api/accounts/{account['id']}/transactions")).json()
    assert txs["total"] == 0

    raw = await client.get(f"/api/imports/{batch_id}/raw")
    assert raw.content == CSV
    listed = (await client.get("/api/imports", params={"account_id": account["id"]})).json()
    assert len(listed) == 2
    assert (await client.delete(f"/api/imports/{batch_id}")).status_code == 204


async def test_identical_rows_without_ids_are_counted(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    account = await make_account(client)
    two = b"date,type,amount\n2025-01-02,deposit,100\n2025-01-02,deposit,100\n"
    first = await upload(client, account["id"], two)
    assert statuses(first) == ["new", "new"]
    await client.post(f"/api/imports/{first['batch']['id']}/commit", json={})
    three = two + b"2025-01-02,deposit,100\n"
    assert statuses(await upload(client, account["id"], three)) == ["duplicate", "duplicate", "new"]


async def test_custom_mapping_and_date_format(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    account = await make_account(client, wrapper="gia", currency="USD")
    content = b"When;What;Cash\n01/31/2025;Interest;(1.50)\n02/01/2025;Withdrawal;-20\n"
    preview = await upload(client, account["id"], content)
    assert set(preview["missing_fields"]) == {"date", "type"}  # "Cash" is an amount alias
    assert statuses(preview) == ["error", "error"]

    options = {
        "mapping": {"date": "When", "type": "What", "amount": "Cash"},
        "date_format": "%m/%d/%Y",
    }
    response = await client.put(f"/api/imports/{preview['batch']['id']}/options", json=options)
    preview = response.json()
    assert statuses(preview) == ["new", "new"]
    rows = [
        (r["data"]["trade_date"], r["data"]["amount"], r["data"]["currency"])
        for r in preview["rows"]
    ]
    assert rows == [("2025-01-31", "-1.5", "USD"), ("2025-02-01", "-20", "USD")]

    bad = await client.put(
        f"/api/imports/{preview['batch']['id']}/options",
        json={"mapping": {"date": "Nope", "type": "What", "amount": "Cash"}},
    )
    assert bad.status_code == 422


async def test_rejects_manual_accounts_and_non_csv(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    manual = await make_account(client, name="Pension", wrapper="workplace_dc")
    response = await client.post(
        "/api/imports",
        data={"account_id": manual["id"]},
        files={"file": ("x.csv", b"date,type,amount\n2025-01-01,deposit,1\n", "text/csv")},
    )
    assert response.status_code == 422
    ledger = await make_account(client)
    response = await client.post(
        "/api/imports",
        data={"account_id": ledger["id"]},
        files={"file": ("x.csv", b"only a header\n", "text/csv")},
    )
    assert response.status_code == 422


async def test_imports_are_isolated(
    app: FastAPI,
    client: AsyncClient,
    login_as: LoginAs,
    db: async_sessionmaker[AsyncSession],
) -> None:
    await login_as(client)
    account = await make_account(client)
    instrument = await make_instrument(client)
    preview = await upload(client, account["id"], CSV)
    b = preview["batch"]["id"]
    [file] = preview["batch"]["files"]
    f = file["id"]

    _, _, token = await create_foreign_household(db)
    async with make_client(app) as intruder:
        intruder.cookies.set(SESSION_COOKIE, token)
        assert (await intruder.get("/api/imports")).json() == []
        for method, url, body in [
            ("GET", f"/api/imports/{b}", None),
            ("GET", f"/api/imports/{b}/raw", None),
            ("PUT", f"/api/imports/{b}/options", {}),
            ("POST", f"/api/imports/{b}/mappings", {"key": "X", "instrument_id": instrument["id"]}),
            ("POST", f"/api/imports/{b}/instruments", None),
            ("POST", f"/api/imports/{b}/commit", {}),
            ("POST", f"/api/imports/{b}/undo", None),
            ("DELETE", f"/api/imports/{b}", None),
            ("GET", f"/api/imports/{b}/files/{f}/raw", None),
            ("DELETE", f"/api/imports/{b}/files/{f}", None),
        ]:
            response = await intruder.request(method, url, json=body)
            assert response.status_code == 404, (method, url)
        response = await intruder.post(
            f"/api/imports/{b}/files", files={"file": ("x.csv", CSV, "text/csv")}
        )
        assert response.status_code == 404
        response = await intruder.post(
            "/api/imports",
            data={"account_id": account["id"]},
            files={"file": ("x.csv", CSV, "text/csv")},
        )
        assert response.status_code == 404
        # Their own batch can't map to my instrument.
        theirs = await make_account(intruder, name="Theirs")
        their_batch = (await upload(intruder, theirs["id"], CSV))["batch"]["id"]
        response = await intruder.post(
            f"/api/imports/{their_batch}/mappings",
            json={"key": "MYSTERY", "instrument_id": instrument["id"]},
        )
        assert response.status_code == 422

    assert statuses((await client.get(f"/api/imports/{b}")).json())[0] == "new"
