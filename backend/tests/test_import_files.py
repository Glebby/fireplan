"""Imports of several files at once (#19): one combined preview, commit and undo. Fictional
data only."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from fireplan.api.imports import MAX_UPLOAD_BODY
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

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


def cash_rows(*rows: tuple[str, str, str]) -> bytes:
    """A statement with cash transactions (type, amount, transaction ID) on 3 Apr 2025."""
    cells = "".join(
        f'<CashTransaction type="{kind}" currency="GBP" dateTime="20250403;202000" '
        f'amount="{amount}" transactionID="{tid}" description="EXAMPLE DATA FEE" />'
        for kind, amount, tid in rows
    )
    return flex(statement(body=f"<CashTransactions>{cells}</CashTransactions>"))


async def post_files(client: AsyncClient, account_id: str, *files: tuple[str, bytes]) -> Any:
    response = await client.post(
        "/api/imports",
        data={"account_id": account_id},
        files=[("file", (name, content, "application/xml")) for name, content in files],
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_a_fee_reversed_in_one_file_is_skipped_in_the_other(
    client: AsyncClient, login_as: LoginAs
) -> None:
    """One statement ran before IBKR reversed a fee; the later one has both."""
    await login_as(client)
    a = (await make_account(client, wrapper="gia"))["id"]
    early = cash_rows(("Other Fees", "-0.02", "51"))
    late = cash_rows(("Other Fees", "-0.02", "51"), ("Other Fees", "0.02", "52"))
    for files in (
        (("early.xml", early), ("late.xml", late)),
        (("late.xml", late), ("early.xml", early)),
    ):
        preview = await post_files(client, a, *files)
        assert {r["status"] for r in preview["rows"]} == {"ignored"}, preview["rows"]
        await client.delete(f"/api/imports/{preview['batch']['id']}")

    # Two identical fees and one reversal: one fee stands, however each file paired them.
    early = cash_rows(("Other Fees", "-0.02", "51"), ("Other Fees", "0.02", "52"))
    late = cash_rows(
        ("Other Fees", "-0.02", "51"), ("Other Fees", "-0.02", "53"), ("Other Fees", "0.02", "52")
    )
    for files in (
        (("early.xml", early), ("late.xml", late)),
        (("late.xml", late), ("early.xml", early)),
    ):
        preview = await post_files(client, a, *files)
        assert statuses(preview).count("new") == 1, preview["rows"]
        await client.delete(f"/api/imports/{preview['batch']['id']}")


async def test_ledger_copies_count_against_every_file(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    a = (await make_account(client))["id"]
    row = b"2025-01-02,deposit,50\n"
    first = await upload_files(client, a, ("one.csv", HEADER + row))
    await post_ok(client, f"/api/imports/{first['batch']['id']}/commit", {}, 200)
    # The ledger has 1; the files have 2 and 3: the batch adds 2 more, to 3 in all.
    preview = await upload_files(
        client, a, ("two.csv", HEADER + row * 2), ("three.csv", HEADER + row * 3)
    )
    assert statuses(preview).count("new") == 2


async def test_a_conversion_in_two_files_imports_once(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    a = (await make_account(client, wrapper="gia"))["id"]
    fx = flex(
        statement(
            body='<Trades><Trade assetCategory="CASH" symbol="GBP.USD" currency="USD" '
            'tradeDate="20250701" buySell="BUY" quantity="100" proceeds="-125" '
            'transactionID="77" /></Trades>'
        )
    )
    preview = await post_files(client, a, ("a.xml", fx), ("b.xml", fx))
    assert sorted(statuses(preview)) == ["duplicate", "duplicate", "new", "new"]
    # Same-named files are told apart by position.
    preview = await post_files(client, a, ("statement.xml", fx), ("statement.xml", fx))
    notes = [w for w in preview["effect"]["warnings"] if w.startswith("statement.xml (#")]
    assert {n.split(":")[0] for n in notes} == {"statement.xml (#1)", "statement.xml (#2)"}


async def test_file_limits_and_edits_are_checked(
    client: AsyncClient, login_as: LoginAs, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_as(client)
    a = (await make_account(client))["id"]
    monkeypatch.setattr("fireplan.api.imports.MAX_FILES", 2)
    b = (await upload_files(client, a, ("a.csv", EARLY), ("b.csv", LATE)))["batch"]["id"]
    # The limit counts the files already in the batch.
    response = await client.post(
        f"/api/imports/{b}/files", files=[("file", ("c.csv", EARLY, "text/csv"))]
    )
    assert (response.status_code, response.json()["detail"]) == (
        422,
        "An import has at most 2 files",
    )
    monkeypatch.undo()
    # The row limit counts every file.
    monkeypatch.setattr("fireplan.portfolio.importing.MAX_ROWS", 5)
    error = await upload_files(client, a, ("a.csv", EARLY), ("b.csv", LATE), code=422)
    assert error["detail"] == "The files have more than 5 rows"
    monkeypatch.undo()

    # A file of another batch isn't this batch's.
    other = (await upload_files(client, a, ("x.csv", EARLY)))["batch"]
    response = await client.delete(f"/api/imports/{b}/files/{other['files'][0]['id']}")
    assert response.status_code == 404
    assert (
        await client.get(f"/api/imports/{b}/files/{other['files'][0]['id']}/raw")
    ).status_code == 404

    # Holdings snapshots take no more files.
    snap = (await upload_files(client, a, ("p.csv", PORTFOLIO)))["batch"]["id"]
    response = await client.post(
        f"/api/imports/{snap}/files", files=[("file", ("p2.csv", PORTFOLIO, "text/csv"))]
    )
    assert response.status_code == 422
    assert "snapshot" in response.json()["detail"]

    # One CSV re-read as IBKR XML gets the parser's message, not a mixed-format one.
    response = await client.put(f"/api/imports/{other['id']}/options", json={"source": "ibkr"})
    assert response.status_code == 422
    assert "same format" not in response.json()["detail"]
    # So do several CSVs: they are all in one format, just not this one.
    response = await client.put(f"/api/imports/{b}/options", json={"source": "ibkr"})
    assert response.status_code == 422
    assert "same format" not in response.json()["detail"]
    # Mixed formats are named readably.
    error = await upload_files(client, a, ("a.csv", EARLY), ("b.xml", EXPORT), code=422)
    assert error["detail"] == (
        "The files must all be in the same format: a.csv (not Flex XML), b.xml (IBKR Flex XML)"
    )


async def test_oversized_uploads_are_refused_before_reading(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    a = (await make_account(client))["id"]
    size = MAX_UPLOAD_BODY + 1
    response = await client.post(
        "/api/imports",
        data={"account_id": a},
        files=[("file", ("big.csv", b"x" * size, "text/csv"))],
    )
    assert response.status_code == 413

    # Without a Content-Length (chunked), it's refused once the limit is passed.
    async def chunked() -> AsyncIterator[bytes]:
        yield (
            b'--b\r\nContent-Disposition: form-data; name="account_id"\r\n\r\n'
            + a.encode()
            + b'\r\n--b\r\nContent-Disposition: form-data; name="file"; filename="big.csv"\r\n'
            b"Content-Type: text/csv\r\n\r\n"
        )
        for _ in range(size // (1024 * 1024) + 1):
            yield b"x" * (1024 * 1024)
        yield b"\r\n--b--\r\n"

    response = await client.post(
        "/api/imports",
        content=chunked(),
        headers={"Content-Type": "multipart/form-data; boundary=b"},
    )
    assert response.status_code == 413
    # Other files endpoint too.
    b = (await upload_files(client, a, ("a.csv", EARLY)))["batch"]["id"]
    response = await client.post(
        f"/api/imports/{b}/files", files=[("file", ("big.csv", b"x" * size, "text/csv"))]
    )
    assert response.status_code == 413


async def test_the_preview_does_not_wait_for_a_busy_batch(
    client: AsyncClient, login_as: LoginAs, db: async_sessionmaker[AsyncSession]
) -> None:
    await login_as(client)
    a = (await make_account(client))["id"]
    preview = await upload_files(client, a, ("a.csv", EARLY), ("b.csv", LATE))
    batch_id = preview["batch"]["id"]
    async with db() as other:  # another request is changing the batch
        await other.execute(
            text("SELECT id FROM import_batches WHERE id = :id FOR NO KEY UPDATE"),
            {"id": batch_id},
        )
        response = await client.get(f"/api/imports/{batch_id}")
        assert response.status_code == 200
        assert statuses(response.json()) == statuses(preview)  # the stored rows
        await other.rollback()
    # Once it's free, the preview re-resolves as usual; a deleted batch is a 404.
    assert (await client.get(f"/api/imports/{batch_id}")).status_code == 200
    await client.delete(f"/api/imports/{batch_id}")
    assert (await client.get(f"/api/imports/{batch_id}")).status_code == 404
    response = await client.post(f"/api/imports/{batch_id}/commit", json={})
    assert response.status_code == 404


def test_batches_staged_before_several_files_keep_their_statement() -> None:
    from types import SimpleNamespace

    from fireplan.api.imports import _statements

    legacy = SimpleNamespace(options={"statement": {"account_id": "U9990001"}})
    assert _statements(legacy) == [{"account_id": "U9990001"}]  # type: ignore[arg-type]
    assert _statements(SimpleNamespace(options={})) == []  # type: ignore[arg-type]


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
