"""Imports of several files at once (#19): one combined preview, commit and undo. Fictional
data only."""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient

from .conftest import LoginAs
from .portfolio_helpers import make_account, post_ok
from .test_ajbell import PORTFOLIO
from .test_ibkr import EXPORT, VUSA_ATTRS, flex, statement, upload_xml
from .test_imports import statuses

HEADER = b"date,type,amount\n"
# Two yearly exports that overlap in December 2024. Without IDs, rows are deduplicated by
# their content; the two equal deposits on 2 Jan 2025 are genuinely two.
EARLY = HEADER + b"2024-11-01,deposit,500\n2024-12-02,deposit,100\n2024-12-03,interest,1\n"
LATE = (
    HEADER
    + b"2024-12-02,deposit,100\n2024-12-03,interest,1\n"
    + b"2025-01-02,deposit,50\n2025-01-02,deposit,50\n"
)


async def upload_files(
    client: AsyncClient, account_id: str, *files: tuple[str, bytes], code: int = 201
) -> Any:
    response = await client.post(
        "/api/imports",
        data={"account_id": account_id},
        files=[("file", (name, content, "text/csv")) for name, content in files],
    )
    assert response.status_code == code, response.text
    return response.json()


def rows_by_file(preview: dict[str, Any]) -> list[tuple[str, int, str, str]]:
    names = {f["id"]: f["filename"] for f in preview["batch"]["files"]}
    return [
        (names[r["file_id"]], r["file_row"], r["data"]["trade_date"], r["status"])
        for r in preview["rows"]
    ]


async def test_overlapping_files_combine_into_one_import(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    a = (await make_account(client))["id"]
    preview = await upload_files(client, a, ("2024.csv", EARLY), ("2025.csv", LATE))
    batch = preview["batch"]
    assert [(f["filename"], f["rows"]) for f in batch["files"]] == [
        ("2024.csv", 3),
        ("2025.csv", 4),
    ]
    assert batch["filename"] == "2024.csv"
    # Combined in date order (stable: the first file's copy of an overlap comes first).
    assert rows_by_file(preview) == [
        ("2024.csv", 1, "2024-11-01", "new"),
        ("2024.csv", 2, "2024-12-02", "new"),
        ("2025.csv", 1, "2024-12-02", "duplicate"),
        ("2024.csv", 3, "2024-12-03", "new"),
        ("2025.csv", 2, "2024-12-03", "duplicate"),
        ("2025.csv", 3, "2025-01-02", "new"),
        ("2025.csv", 4, "2025-01-02", "new"),
    ]
    assert {r["message"] for r in preview["rows"] if r["status"] == "duplicate"} == {
        "Also in another file of this import"
    }
    # The preview's effect covers both files: 500 + 100 + 1 + 50 + 50.
    assert preview["effect"]["cash_after"][0]["amount"] == "701"

    committed = await post_ok(client, f"/api/imports/{batch['id']}/commit", {}, 200)
    assert committed["created"] == 5
    # Uploading the later year again finds everything already in the ledger.
    again = await upload_files(client, a, ("2025.csv", LATE))
    assert statuses(again) == ["duplicate"] * 4
    # Undo takes out both files' transactions.
    undone = (await client.post(f"/api/imports/{batch['id']}/undo")).json()
    assert (undone["status"], undone["transactions"]) == ("undone", 0)

    # Each original file can be downloaded.
    second = batch["files"][1]
    raw = await client.get(f"/api/imports/{batch['id']}/files/{second['id']}/raw")
    assert raw.content == LATE
    assert (await client.get(f"/api/imports/{batch['id']}/raw")).content == EARLY


async def test_the_file_with_most_copies_decides(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    a = (await make_account(client))["id"]
    one = HEADER + b"2025-01-02,deposit,50\n"
    three = HEADER + b"2025-01-02,deposit,50\n" * 3
    preview = await upload_files(client, a, ("one.csv", one), ("three.csv", three))
    assert sorted(statuses(preview)) == ["duplicate", "new", "new", "new"]


async def test_files_can_be_added_and_removed_before_committing(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    a = (await make_account(client))["id"]
    preview = await upload_files(client, a, ("2024.csv", EARLY))
    b = preview["batch"]["id"]
    response = await client.post(
        f"/api/imports/{b}/files", files=[("file", ("2025.csv", LATE, "text/csv"))]
    )
    assert response.status_code == 200, response.text
    preview = response.json()
    assert [f["filename"] for f in preview["batch"]["files"]] == ["2024.csv", "2025.csv"]
    assert statuses(preview).count("new") == 5

    # Removing the first file: its rows go, and the other file's overlap becomes new.
    first = preview["batch"]["files"][0]["id"]
    response = await client.delete(f"/api/imports/{b}/files/{first}")
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["batch"]["filename"] == "2025.csv"
    assert statuses(preview) == ["new"] * 4
    # The last file can't be removed; the import is discarded instead.
    last = preview["batch"]["files"][0]["id"]
    assert (await client.delete(f"/api/imports/{b}/files/{last}")).status_code == 409

    # Added files must be in the batch's format.
    response = await client.post(
        f"/api/imports/{b}/files", files=[("file", ("ibkr.xml", EXPORT, "application/xml"))]
    )
    assert response.status_code == 422
    # Committed batches can't change.
    await post_ok(client, f"/api/imports/{b}/commit", {}, 200)
    response = await client.post(
        f"/api/imports/{b}/files", files=[("file", ("2024.csv", EARLY, "text/csv"))]
    )
    assert response.status_code == 409


async def test_files_must_share_a_format_and_limits(
    client: AsyncClient, login_as: LoginAs, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_as(client)
    a = (await make_account(client))["id"]
    error = await upload_files(client, a, ("a.csv", EARLY), ("b.xml", EXPORT), code=422)
    assert error["detail"].startswith("The files must all be in the same format")
    # Snapshots are of one day: one at a time.
    error = await upload_files(client, a, ("p1.csv", PORTFOLIO), ("p2.csv", PORTFOLIO), code=422)
    assert "snapshot" in error["detail"]
    # A file's own problem names the file.
    error = await upload_files(
        client, a, ("a.csv", EARLY), ("bad.csv", b"only a header\n"), code=422
    )
    assert error["detail"].startswith("bad.csv: ")
    monkeypatch.setattr("fireplan.api.imports.MAX_FILES", 2)
    error = await upload_files(client, a, *[("a.csv", EARLY)] * 3, code=422)
    assert error["detail"] == "An import has at most 2 files"


def next_year(xml: bytes, positions: str = "12") -> bytes:
    """The fixture's statement moved to 2026, with no activity: same holdings and cash."""
    body = statement(body="").replace('fromDate="20250101"', 'fromDate="20260101"')
    body = body.replace('toDate="20251231"', 'toDate="20261231"')
    return flex(body.replace('position="12"', f'position="{positions}"'))


async def test_ibkr_statements_are_each_reconciled_at_their_own_end(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    a = (await make_account(client, wrapper="gia"))["id"]
    response = await client.post(
        "/api/imports",
        data={"account_id": a},
        files=[
            ("file", ("2025.xml", EXPORT, "application/xml")),
            ("file", ("2026.xml", next_year(EXPORT, positions="13"), "application/xml")),
        ],
    )
    assert response.status_code == 201, response.text
    preview = response.json()
    assert preview["batch"]["source"] == "ibkr"
    assert (await client.get(f"/api/accounts/{a}")).json()["broker_account_id"] == "U9990001"
    b = preview["batch"]["id"]
    preview = await post_ok(client, f"/api/imports/{b}/instruments", {"keys": ["LSE:VUSA"]}, 200)
    # Each statement is checked on its own last day, and the notes name the file: 2025 agrees
    # with the ledger; 2026 claims a unit the ledger doesn't have.
    warnings = [w for w in preview["effect"]["warnings"] if "IBKR reports" in w]
    assert len(warnings) == 1, warnings
    assert warnings[0].startswith("2026.xml: IBKR reports 13 units of ")
    assert warnings[0].endswith(" on 31 Dec 2026; the ledger would have 12.")

    # Files for another IBKR account aren't mixed in.
    other = flex(statement("U9990002", body=""))
    await client.delete(f"/api/imports/{preview['batch']['id']}")
    response = await client.post(
        "/api/imports",
        data={"account_id": a},
        files=[
            ("file", ("2025.xml", EXPORT, "application/xml")),
            ("file", ("other.xml", other, "application/xml")),
        ],
    )
    assert response.status_code == 422
    assert response.json()["detail"].startswith(
        "other.xml: This file has no statement for this account's IBKR ID U9990001"
    )


async def test_ibkr_rows_in_two_files_import_once(client: AsyncClient, login_as: LoginAs) -> None:
    """Overlapping IBKR statements: rows with the same transaction ID are one."""
    await login_as(client)
    a = (await make_account(client, wrapper="gia"))["id"]
    trade = (
        f'<Trades><Trade {VUSA_ATTRS} currency="GBP" tradeDate="20250110" buySell="BUY" '
        'quantity="10" tradePrice="80" netCash="-803" transactionID="1001" /></Trades>'
    )
    first = await upload_xml(client, a, flex(statement(body=trade)))
    b = first["batch"]["id"]
    response = await client.post(
        f"/api/imports/{b}/files", files=[("file", ("again.xml", EXPORT, "application/xml"))]
    )
    assert response.status_code == 200, response.text
    preview = await post_ok(client, f"/api/imports/{b}/instruments", {"keys": ["LSE:VUSA"]}, 200)
    rows = [r for r in preview["rows"] if r["data"].get("external_id") == "1001"]
    assert [(r["status"], r["message"]) for r in rows] == [
        ("new", None),
        ("duplicate", "Also earlier in this import (same ID)"),
    ]
