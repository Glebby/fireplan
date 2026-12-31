"""IBKR Flex Web Service: credentials, the client, and the scheduled/manual sync (issue #13).
Fictional data only; no test touches the real internet."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fireplan.api import imports as imports_api
from fireplan.jobs import ibkr_sync
from fireplan.models import Account, ImportBatch, ImportFile, ImportRow, ImportRowStatus, Provider
from fireplan.portfolio import flex
from fireplan.repositories.portfolio import SyncHoldsRepository
from httpx import AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .conftest import BOB, FakeNetwork, JobRunner, LoginAs, create_foreign_household, make_client
from .portfolio_helpers import make_account, make_instrument, post_ok
from .test_ibkr import VUSA_ATTRS, statement
from .test_ibkr import flex as flex_file

TOKEN = "123456789012345678901234"
QUERY = "987654"
GET_URL = "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/GetStatement"

CLEAN = """
  <Trades>
    <Trade accountId="U9990001" {vusa} currency="GBP" tradeDate="20250110"
        dateTime="20250110;093000" buySell="BUY" quantity="10" tradePrice="80" proceeds="-800"
        ibCommission="-3" ibCommissionCurrency="GBP" netCash="-803" transactionID="1001" />
  </Trades>
  <CashTransactions>
    <CashTransaction accountId="U9990001" type="Deposits/Withdrawals" currency="GBP"
        dateTime="20250105" amount="1000" transactionID="2001" description="DEPOSIT" />
    {more}
  </CashTransactions>
  <Transfers />
"""
OPTION = """
    <Trade accountId="U9990001" assetCategory="OPT" symbol="XYZ 250620C00010000"
        currency="USD" tradeDate="20250120" buySell="BUY" quantity="1" netCash="-12"
        transactionID="1005" />
"""
SECOND_DEPOSIT = """
    <CashTransaction accountId="U9990001" type="Deposits/Withdrawals" currency="GBP"
        dateTime="20250301" amount="50" transactionID="2002" description="DEPOSIT" />
"""


def body(*, more: str = "", option: bool = False) -> str:
    text = CLEAN.format(vusa=VUSA_ATTRS, more=more)
    return text.replace("</Trades>", OPTION + "</Trades>") if option else text


def export(account: str = "U9990001", **kwargs: Any) -> bytes:
    return flex_file(statement(account, body(**kwargs)))


def response(status: str, **fields: str) -> httpx.Response:
    inner = "".join(f"<{k}>{v}</{k}>" for k, v in fields.items())
    xml = (
        '<FlexStatementResponse timestamp="31 December, 2026 10:00 AM EST">'
        f"<Status>{status}</Status>{inner}</FlexStatementResponse>"
    )
    return httpx.Response(200, content=xml.encode())


def ibkr(
    statement_xml: bytes, *, pending: int = 0, send_error: int | None = None
) -> Callable[[httpx.Request], httpx.Response]:
    """A fake IBKR: SendRequest answers a reference (or `send_error`); GetStatement says "in
    progress" `pending` times, then answers the statement. Anything else is a 404."""
    state = {"pending": pending}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.copy_with(query=None) == httpx.URL(flex.SEND_URL):
            assert request.url.params["t"] == TOKEN and request.url.params["q"] == QUERY
            if send_error is not None:
                return response("Fail", ErrorCode=str(send_error), ErrorMessage="Refused")
            return response("Success", ReferenceCode="5550001", Url=GET_URL)
        if request.url.copy_with(query=None) == httpx.URL(GET_URL):
            assert request.url.params["q"] == "5550001"
            if state["pending"]:
                state["pending"] -= 1
                return response("Warn", ErrorCode="1019", ErrorMessage="In progress")
            return httpx.Response(200, content=statement_xml)
        return httpx.Response(404)

    return handler


@pytest.fixture(autouse=True)
def no_waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    waited: list[float] = []

    async def sleep(seconds: float) -> None:
        waited.append(seconds)

    monkeypatch.setattr(flex, "_sleep", sleep)
    return waited


async def ibkr_provider(client: AsyncClient, *, credentials: bool = True) -> str:
    provider = await post_ok(
        client, "/api/providers", {"name": "Interactive Brokers", "integration": "ibkr"}
    )
    if credentials:
        response = await client.put(
            f"/api/providers/{provider['id']}/credentials", json={"token": TOKEN, "query_id": QUERY}
        )
        assert response.status_code == 200, response.text
    return str(provider["id"])


async def ibkr_account(client: AsyncClient, provider_id: str, broker_id: str = "U9990001") -> str:
    account = await make_account(
        client,
        name=f"IBKR {broker_id}",
        wrapper="gia",
        provider_id=provider_id,
        broker_account_id=broker_id,
    )
    return str(account["id"])


async def sync(jobs: JobRunner, client: AsyncClient, provider_id: str) -> dict[str, Any]:
    """Queues "Sync now", runs it, and returns the sync's job run."""
    response = await client.post(f"/api/providers/{provider_id}/sync")
    assert response.status_code == 202, response.text
    await jobs.run_pending()
    runs = (await client.get("/api/jobs/runs")).json()
    run: dict[str, Any] = next(r for r in runs if r["task"] == "ibkr_sync")
    return run


async def imports_of(client: AsyncClient, account_id: str) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = (
        await client.get("/api/imports", params={"account_id": account_id})
    ).json()
    return result


# --- client -----------------------------------------------------------------------------


async def test_the_client_polls_until_the_statement_is_ready(no_waits: list[float]) -> None:
    raw = export()
    async with httpx.AsyncClient(transport=httpx.MockTransport(ibkr(raw, pending=2))) as http:
        assert await flex.fetch_statement(http, token=TOKEN, query_id=QUERY) == raw
    assert no_waits == [flex.POLL_DELAYS[0], *flex.POLL_DELAYS[:2]]


@pytest.mark.parametrize(
    ("code", "message"),
    [
        (1012, "token has expired"),
        (1015, "token is invalid"),
        (1013, "IP address"),
        (1099, "error 1099"),
    ],
)
async def test_refusals_have_safe_messages(code: int, message: str) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(ibkr(b"", send_error=code))) as http:
        with pytest.raises(flex.FlexError) as caught:
            await flex.fetch_statement(http, token=TOKEN, query_id=QUERY)
    assert message in str(caught.value) and TOKEN not in str(caught.value)
    assert caught.value.code == code


async def test_rate_limits_are_retried_and_slow_statements_give_up(no_waits: list[float]) -> None:
    calls = {"send": 0}
    statement_handler = ibkr(export(), pending=len(flex.POLL_DELAYS) + 1)

    def handler(request: httpx.Request) -> httpx.Response:
        if "SendRequest" in request.url.path:
            calls["send"] += 1
            if calls["send"] == 1:
                return response("Fail", ErrorCode="1018", ErrorMessage="Too many")
        return statement_handler(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(flex.FlexError) as caught:
            await flex.fetch_statement(http, token=TOKEN, query_id=QUERY)
    assert calls["send"] == 2 and caught.value.code == flex.IN_PROGRESS
    assert no_waits[0] == flex.SEND_RETRY_DELAYS[0]


@pytest.mark.parametrize(
    "answer",
    [
        lambda r: response("Success", ReferenceCode="1", Url="https://attacker.example.com/x"),
        lambda r: response(
            "Success", ReferenceCode="1", Url="http://ndcdyn.interactivebrokers.com/x"
        ),
        lambda r: httpx.Response(503),
        lambda r: httpx.Response(200, content=b"<html>maintenance</html>"),
    ],
)
async def test_unexpected_answers_are_errors(
    answer: Callable[[httpx.Request], httpx.Response],
) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as http:
        with pytest.raises(flex.FlexError) as caught:
            await flex.fetch_statement(http, token=TOKEN, query_id=QUERY)
    assert TOKEN not in str(caught.value)


async def test_unreachable_ibkr_is_an_error() -> None:
    def offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(offline)) as http:
        with pytest.raises(flex.FlexError, match="Couldn't reach"):
            await flex.send_request(http, token=TOKEN, query_id=QUERY)


# --- credentials API ------------------------------------------------------------------------


async def test_credentials_are_saved_encrypted_and_never_returned(
    client: AsyncClient, login_as: LoginAs, db: async_sessionmaker[AsyncSession]
) -> None:
    await login_as(client)
    pid = await ibkr_provider(client, credentials=False)
    listed = (await client.get("/api/providers")).json()
    assert listed[0]["has_credentials"] is False

    response = await client.put(
        f"/api/providers/{pid}/credentials", json={"token": TOKEN, "query_id": QUERY}
    )
    assert response.status_code == 200
    assert response.json()["has_credentials"] is True
    assert TOKEN not in response.text and QUERY not in response.text
    listed = await client.get("/api/providers")
    assert listed.json()[0]["has_credentials"] is True and TOKEN not in listed.text
    async with db() as session:
        sealed = await session.scalar(select(Provider.credentials_encrypted))
    assert sealed and TOKEN not in sealed and QUERY not in sealed

    response = await client.delete(f"/api/providers/{pid}/credentials")
    assert response.status_code == 204
    assert (await client.get("/api/providers")).json()[0]["has_credentials"] is False


async def test_credentials_are_validated_and_only_for_ibkr(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    pid = await ibkr_provider(client, credentials=False)
    for bad in (
        {"token": "abc def", "query_id": QUERY},
        {"token": TOKEN, "query_id": "q1"},
        {"token": "", "query_id": QUERY},
    ):
        response = await client.put(f"/api/providers/{pid}/credentials", json=bad)
        assert response.status_code == 422, bad
    other = await post_ok(client, "/api/providers", {"name": "Some bank"})
    response = await client.put(
        f"/api/providers/{other['id']}/credentials", json={"token": TOKEN, "query_id": QUERY}
    )
    assert response.status_code == 422
    for path in ("credentials/test", "sync"):
        assert (await client.post(f"/api/providers/{other['id']}/{path}")).status_code == 422
        assert (await client.post(f"/api/providers/{pid}/{path}")).status_code == 422  # none saved


async def test_leaving_the_ibkr_integration_deletes_the_credentials(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    pid = await ibkr_provider(client)
    renamed = (await client.patch(f"/api/providers/{pid}", json={"name": "IBKR"})).json()
    assert renamed["has_credentials"] is True
    changed = (await client.patch(f"/api/providers/{pid}", json={"integration": "none"})).json()
    assert changed["has_credentials"] is False


async def test_only_admins_change_credentials(
    app: FastAPI, client: AsyncClient, login_as: LoginAs, network: FakeNetwork
) -> None:
    await login_as(client)
    pid = await ibkr_provider(client)
    async with make_client(app) as member:
        await login_as(member, BOB)
        body = {"token": TOKEN, "query_id": QUERY}
        assert (await member.put(f"/api/providers/{pid}/credentials", json=body)).status_code == 403
        assert (await member.delete(f"/api/providers/{pid}/credentials")).status_code == 403
        network.handler = ibkr(b"")
        assert (await member.post(f"/api/providers/{pid}/credentials/test")).status_code == 200
        assert (await member.post(f"/api/providers/{pid}/sync")).status_code == 202


async def test_testing_credentials_asks_ibkr(
    client: AsyncClient, login_as: LoginAs, network: FakeNetwork
) -> None:
    await login_as(client)
    pid = await ibkr_provider(client)
    network.handler = ibkr(b"")
    response = await client.post(f"/api/providers/{pid}/credentials/test")
    assert response.status_code == 200, response.text
    assert [r.url.path for r in network.requests] == [
        "/AccountManagement/FlexWebService/SendRequest"
    ]

    network.handler = ibkr(b"", send_error=1012)
    response = await client.post(f"/api/providers/{pid}/credentials/test")
    assert response.status_code == 409
    assert "expired" in response.json()["detail"] and TOKEN not in response.text


async def test_providers_of_other_households_are_not_found(
    app: FastAPI, client: AsyncClient, login_as: LoginAs, db: async_sessionmaker[AsyncSession]
) -> None:
    await login_as(client)
    pid = await ibkr_provider(client)
    _, _, token = await create_foreign_household(db)
    async with make_client(app) as mallory:
        mallory.cookies.set("fireplan_session", token)
        body = {"token": TOKEN, "query_id": QUERY}
        assert (
            await mallory.put(f"/api/providers/{pid}/credentials", json=body)
        ).status_code == 404
        assert (await mallory.delete(f"/api/providers/{pid}/credentials")).status_code == 404
        assert (await mallory.post(f"/api/providers/{pid}/credentials/test")).status_code == 404
        assert (await mallory.post(f"/api/providers/{pid}/sync")).status_code == 404
    assert (await client.get("/api/providers")).json()[0]["has_credentials"] is True


# --- sync ---------------------------------------------------------------------------------


async def test_a_statement_that_resolves_is_committed(
    client: AsyncClient, login_as: LoginAs, jobs: JobRunner, db: async_sessionmaker[AsyncSession]
) -> None:
    await login_as(client)
    await make_instrument(client, catalogue_ticker="VUSA")
    pid = await ibkr_provider(client)
    a = await ibkr_account(client, pid)
    jobs.handler = ibkr(export(), pending=1)

    run = await sync(jobs, client, pid)
    assert run["status"] == "succeeded", run
    assert run["stats"] == {
        "accounts": 1,
        "committed": 1,
        "staged": 0,
        "nothing_new": 0,
        "transactions": 2,
        "unmatched_statements": 0,
    }
    [batch] = await imports_of(client, a)
    assert (batch["status"], batch["origin"], batch["source"]) == ("committed", "sync", "ibkr")
    txs = (await client.get(f"/api/accounts/{a}/transactions")).json()["items"]
    assert sorted(t["type"] for t in txs) == ["buy", "deposit"]
    # Sync now refreshes market data and valuations after committing.
    assert {"fx", "prices", "revalue"} <= {
        r["task"] for r in (await client.get("/api/jobs/runs")).json()
    }

    # The same statement again has nothing new: no second batch.
    run = await sync(jobs, client, pid)
    assert run["stats"]["committed"] == 0 and run["stats"]["nothing_new"] == 1
    assert len(await imports_of(client, a)) == 1

    # A later statement's duplicates aren't kept once it's committed, but they're counted.
    jobs.handler = ibkr(export(more=SECOND_DEPOSIT))
    run = await sync(jobs, client, pid)
    assert run["stats"]["committed"] == 1 and run["stats"]["transactions"] == 1
    latest = (await imports_of(client, a))[0]
    assert latest["counts"]["new"] == 1 and latest["counts"]["duplicate"] == 2
    assert latest["files"][0]["rows"] == 3
    async with db() as session:
        kept = await session.scalars(
            select(ImportRow.status).where(ImportRow.batch_id == uuid.UUID(latest["id"]))
        )
        assert list(kept) == [ImportRowStatus.NEW]
    detail = (await client.get(f"/api/imports/{latest['id']}")).json()
    assert detail["batch"]["counts"]["duplicate"] == 2


async def test_unresolved_rows_keep_the_batch_staged_and_later_syncs_join_it(
    client: AsyncClient, login_as: LoginAs, jobs: JobRunner
) -> None:
    await login_as(client)
    await make_instrument(client, catalogue_ticker="VUSA")
    pid = await ibkr_provider(client)
    a = await ibkr_account(client, pid)
    jobs.handler = ibkr(export(option=True))

    run = await sync(jobs, client, pid)
    assert run["status"] == "succeeded" and run["stats"]["staged"] == 1
    [batch] = await imports_of(client, a)
    assert (batch["status"], batch["origin"]) == ("staged", "sync")
    assert (await client.get(f"/api/accounts/{a}/transactions")).json()["total"] == 0

    jobs.handler = ibkr(export(option=True, more=SECOND_DEPOSIT))
    await sync(jobs, client, pid)
    [batch] = await imports_of(client, a)
    assert len(batch["files"]) == 2 and batch["status"] == "staged"

    # The user skips the option trade; later syncs no longer wait for it.
    await post_ok(client, f"/api/imports/{batch['id']}/commit", {"skip_invalid": True}, 200)
    third = """
    <CashTransaction accountId="U9990001" type="Deposits/Withdrawals" currency="GBP"
        dateTime="20250401" amount="25" transactionID="2003" description="DEPOSIT" />
    """
    jobs.handler = ibkr(export(option=True, more=SECOND_DEPOSIT + third))
    run = await sync(jobs, client, pid)
    assert run["stats"]["committed"] == 1 and run["stats"]["transactions"] == 1
    latest = (await imports_of(client, a))[0]
    assert latest["status"] == "committed" and latest["counts"]["error"] == 1


async def test_unmapped_instruments_keep_the_batch_staged(
    client: AsyncClient, login_as: LoginAs, jobs: JobRunner
) -> None:
    await login_as(client)
    pid = await ibkr_provider(client)
    a = await ibkr_account(client, pid)
    jobs.handler = ibkr(export())
    run = await sync(jobs, client, pid)
    assert run["stats"]["staged"] == 1
    [batch] = await imports_of(client, a)
    assert batch["status"] == "staged" and batch["counts"]["unmapped"] == 1


async def test_failed_syncs_are_recorded_with_safe_messages(
    client: AsyncClient, login_as: LoginAs, jobs: JobRunner
) -> None:
    await login_as(client)
    pid = await ibkr_provider(client)
    run = await sync(jobs, client, pid)
    assert run["status"] == "failed" and "IBKR account ID" in run["error"]

    a = await ibkr_account(client, pid)
    jobs.handler = ibkr(b"", send_error=1012)
    run = await sync(jobs, client, pid)
    assert run["status"] == "failed" and "expired" in run["error"] and TOKEN not in run["error"]
    assert await imports_of(client, a) == []

    jobs.handler = ibkr(b"<FlexQueryResponse><FlexStatements/></FlexQueryResponse>")
    run = await sync(jobs, client, pid)
    assert run["status"] == "failed" and "can't be read" in run["error"]


async def test_statements_go_to_the_accounts_with_their_ibkr_ids(
    client: AsyncClient, login_as: LoginAs, jobs: JobRunner
) -> None:
    await login_as(client)
    await make_instrument(client, catalogue_ticker="VUSA")
    pid = await ibkr_provider(client)
    a = await ibkr_account(client, pid, "U9990001")
    b = await ibkr_account(client, pid, "U9990002")
    elsewhere = await make_account(
        client, name="Not IBKR", wrapper="gia", broker_account_id="U9990003"
    )
    raw = flex_file(
        statement("U9990001", body()),
        statement("U9990002", body().replace("U9990001", "U9990002")),
        statement("U9990003", body().replace("U9990001", "U9990003")),
        statement("U9990009", body().replace("U9990001", "U9990009")),
    )
    jobs.handler = ibkr(raw)
    run = await sync(jobs, client, pid)
    assert run["stats"]["accounts"] == 2 and run["stats"]["committed"] == 2
    # U9990003's account is held with another provider, and U9990009 has no account.
    assert run["stats"]["unmatched_statements"] == 2
    for account in (a, b):
        assert (await client.get(f"/api/accounts/{account}/transactions")).json()["total"] == 2
    assert await imports_of(client, elsewhere["id"]) == []


async def test_the_daily_job_syncs_each_household_into_its_own_accounts(
    app: FastAPI,
    client: AsyncClient,
    login_as: LoginAs,
    jobs: JobRunner,
    db: async_sessionmaker[AsyncSession],
) -> None:
    await login_as(client)
    await make_instrument(client, catalogue_ticker="VUSA")
    pid = await ibkr_provider(client)
    a = await ibkr_account(client, pid)
    await post_ok(
        client, "/api/providers", {"name": "IBKR without credentials", "integration": "ibkr"}
    )
    _, _, token = await create_foreign_household(db)
    async with make_client(app) as mallory:
        mallory.cookies.set("fireplan_session", token)
        await make_instrument(mallory, catalogue_ticker="VUSA")
        foreign = await ibkr_provider(mallory)
        theirs = await ibkr_account(mallory, foreign, "U9990002")

        # One file with both IBKR accounts' statements: each household takes only its own.
        jobs.handler = ibkr(
            flex_file(
                statement("U9990001", body()),
                statement("U9990002", body(more=SECOND_DEPOSIT).replace("U9990001", "U9990002")),
            )
        )
        await jobs.run("daily")
        their_runs = [
            r for r in (await mallory.get("/api/jobs/runs")).json() if r["task"] == "ibkr_sync"
        ]
        assert len(their_runs) == 1 and their_runs[0]["stats"]["unmatched_statements"] == 1
        their_txs = await mallory.get(f"/api/accounts/{theirs}/transactions")
        assert their_txs.json()["total"] == 3
    runs = [r for r in (await client.get("/api/jobs/runs")).json() if r["task"] == "ibkr_sync"]
    assert len(runs) == 1 and runs[0]["status"] == "succeeded"
    assert runs[0]["stats"]["unmatched_statements"] == 1
    assert (await client.get(f"/api/accounts/{a}/transactions")).json()["total"] == 2
    async with db() as session:
        assert await session.scalar(select(func.count()).select_from(ImportBatch)) == 2
        assert await session.scalar(select(func.count()).select_from(ImportFile)) == 2


THIRD_DEPOSIT = SECOND_DEPOSIT.replace("2002", "2003").replace("20250301", "20250401")


async def synced_then_undone(
    client: AsyncClient, login_as: LoginAs, jobs: JobRunner
) -> tuple[str, str, str]:
    """Provider, account and undone batch: a sync committed two rows, then the user undid it."""
    await login_as(client)
    await make_instrument(client, catalogue_ticker="VUSA")
    pid = await ibkr_provider(client)
    a = await ibkr_account(client, pid)
    jobs.handler = ibkr(export())
    await sync(jobs, client, pid)
    [batch] = await imports_of(client, a)
    await post_ok(client, f"/api/imports/{batch['id']}/undo", {}, 200)
    return pid, a, str(batch["id"])


async def test_rows_of_an_undone_import_are_held_until_skipped(
    client: AsyncClient, login_as: LoginAs, jobs: JobRunner
) -> None:
    pid, a, undone = await synced_then_undone(client, login_as, jobs)

    # They're in the next statement again: the sync doesn't commit them.
    run = await sync(jobs, client, pid)
    assert run["stats"]["staged"] == 1 and run["stats"]["committed"] == 0
    staged = next(b for b in await imports_of(client, a) if b["status"] == "staged")
    assert staged["counts"]["held"] == 2 and staged["counts"]["new"] == 0
    assert "2 rows were in an import you undid" in staged["sync_note"]
    assert (await client.get(f"/api/accounts/{a}/transactions")).json()["total"] == 0

    # Discarding the staged import doesn't make it worse; discarding the undone one keeps the
    # hold. New activity waits with the held rows.
    assert (await client.delete(f"/api/imports/{staged['id']}")).status_code == 204
    assert (await client.delete(f"/api/imports/{undone}")).status_code == 204
    jobs.handler = ibkr(export(more=SECOND_DEPOSIT))
    run = await sync(jobs, client, pid)
    assert run["stats"]["staged"] == 1
    [staged] = await imports_of(client, a)
    assert (staged["counts"]["held"], staged["counts"]["new"]) == (2, 1)

    # The user skips them: only the new deposit goes in, and later syncs commit again.
    done = await post_ok(client, f"/api/imports/{staged['id']}/commit", {"skip_held": True}, 200)
    assert done["created"] == 1
    skipped_in = str(staged["id"])
    jobs.handler = ibkr(export(more=SECOND_DEPOSIT + THIRD_DEPOSIT))
    run = await sync(jobs, client, pid)
    assert run["stats"]["committed"] == 1 and run["stats"]["transactions"] == 1
    assert (await client.get(f"/api/accounts/{a}/transactions")).json()["total"] == 2

    # Undoing the import they were skipped in, then committing it again, keeps them out.
    await post_ok(client, f"/api/imports/{skipped_in}/undo", {}, 200)
    preview = (await client.get(f"/api/imports/{skipped_in}")).json()
    assert preview["batch"]["counts"]["held"] == 2
    done = await post_ok(client, f"/api/imports/{skipped_in}/commit", {"skip_held": True}, 200)
    assert done["created"] == 1


async def test_committing_a_held_import_without_skipping_adds_the_rows_back(
    client: AsyncClient, login_as: LoginAs, jobs: JobRunner
) -> None:
    pid, a, _ = await synced_then_undone(client, login_as, jobs)
    await sync(jobs, client, pid)
    staged = next(b for b in await imports_of(client, a) if b["status"] == "staged")
    preview = (await client.get(f"/api/imports/{staged['id']}")).json()
    assert {r["status"] for r in preview["rows"]} == {"held"}
    effect = preview["effect"]  # as committing adds them
    assert effect["value_after"] != effect["value_before"]
    done = await post_ok(client, f"/api/imports/{staged['id']}/commit", {}, 200)
    assert done["created"] == 2
    assert (await client.get(f"/api/accounts/{a}/transactions")).json()["total"] == 2


async def test_held_rows_can_be_added_back_while_error_rows_are_skipped(
    client: AsyncClient, login_as: LoginAs, jobs: JobRunner
) -> None:
    pid, a, _ = await synced_then_undone(client, login_as, jobs)
    jobs.handler = ibkr(export(option=True))
    await sync(jobs, client, pid)
    staged = next(b for b in await imports_of(client, a) if b["status"] == "staged")
    assert (staged["counts"]["held"], staged["counts"]["error"]) == (2, 1)
    body = {"skip_invalid": True}
    done = await post_ok(client, f"/api/imports/{staged['id']}/commit", body, 200)
    assert done["created"] == 2


async def test_a_full_waiting_import_stops_the_sync_for_that_account(
    client: AsyncClient, login_as: LoginAs, jobs: JobRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(imports_api, "MAX_FILES", 2)
    await login_as(client)
    pid = await ibkr_provider(client)
    a = await ibkr_account(client, pid)
    jobs.handler = ibkr(export())  # VUSA isn't in the catalogue: unmapped
    for _ in range(2):
        await sync(jobs, client, pid)
    run = await sync(jobs, client, pid)
    assert run["status"] == "failed" and "Map its instruments and commit it" in run["error"]
    [batch] = await imports_of(client, a)
    assert len(batch["files"]) == 2
    assert batch["sync_note"] == "2 rows have unmapped instruments: map them."


async def test_one_sync_per_provider_at_a_time(
    client: AsyncClient, login_as: LoginAs, jobs: JobRunner, db: async_sessionmaker[AsyncSession]
) -> None:
    await login_as(client)
    pid = await ibkr_provider(client)
    a = await ibkr_account(client, pid)
    jobs.handler = ibkr(export())
    async with db() as session:
        key = ibkr_sync._lock_key(uuid.UUID(pid))
        await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
        run = await sync(jobs, client, pid)
        await session.rollback()
    assert run["status"] == "failed" and run["error"] == ibkr_sync.ALREADY_RUNNING
    assert await imports_of(client, a) == []


async def test_only_admins_move_a_provider_with_a_token_off_ibkr(
    app: FastAPI, client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    pid = await ibkr_provider(client)
    async with make_client(app) as member:
        await login_as(member, BOB)
        response = await member.patch(f"/api/providers/{pid}", json={"integration": "none"})
        assert response.status_code == 403
        renamed = await member.patch(f"/api/providers/{pid}", json={"name": "IBKR"})
        assert renamed.status_code == 200 and renamed.json()["has_credentials"] is True


async def test_oversized_statements_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(flex, "MAX_BYTES", 1000)
    assert len(export()) > 1000
    async with httpx.AsyncClient(transport=httpx.MockTransport(ibkr(export()))) as http:
        with pytest.raises(flex.FlexError, match="larger than"):
            await flex.fetch_statement(http, token=TOKEN, query_id=QUERY)


async def test_many_holds_are_saved_in_chunks(
    client: AsyncClient, login_as: LoginAs, db: async_sessionmaker[AsyncSession]
) -> None:
    await login_as(client)
    a = uuid.UUID(await ibkr_account(client, await ibkr_provider(client, credentials=False)))
    async with db() as session:
        account = await session.get_one(Account, a)
        repo = SyncHoldsRepository(session, account.household_id)
        await repo.add(a, (f"{i:064x}" for i in range(12_000)))  # > 32,767 parameters at once
        await session.commit()
        assert len(await repo.hashes(a)) == 12_000


def test_credentials_never_show_the_token() -> None:
    assert TOKEN not in repr(flex.Credentials(token=TOKEN, query_id=QUERY))
