"""Imports: upload -> staged rows -> preview (duplicates, unmapped instruments, errors) ->
commit -> optional one-click undo. The original file is kept for re-parsing (decision 51).

The file format is detected from the header: a known broker export (AJ Bell, ...) or the generic
CSV importer with a column mapping (ADR 0008)."""

from __future__ import annotations

import json
import uuid
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile, status
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from fireplan.api.accounts import BROKER_ID_INDEX, BROKER_ID_TAKEN, get_account_or_404
from fireplan.api.instruments import HttpDep, LookupDep, online_hit, price_new
from fireplan.auth.deps import CurrentUser, CurrentUserDep
from fireplan.auth.service import utcnow
from fireplan.db import DbSession
from fireplan.jobs.triggers import RefreshDep, RevaluateDep
from fireplan.models import (
    Account,
    AccountKind,
    ImportBatch,
    ImportFile,
    ImportOrigin,
    ImportRow,
    ImportRowStatus,
    ImportStatus,
    Instrument,
    InstrumentSymbol,
    Price,
    PriceSource,
    SymbolSource,
    Transaction,
    TransactionType,
)
from fireplan.portfolio import brokers, catalogue, creation, matching, price_check, snapshot
from fireplan.portfolio import importing as imp
from fireplan.portfolio import lookup as lk
from fireplan.portfolio.brokers import ibkr
from fireplan.portfolio.holdings import TxRow, Valuer, replay, value_state
from fireplan.portfolio.importing import ParsedRow
from fireplan.portfolio.service import HouseholdLedger, load_ledger
from fireplan.repositories.portfolio import (
    AccountsRepository,
    BatchBusy,
    ImportBatchesRepository,
    InstrumentsRepository,
    PricesRepository,
    SyncHoldsRepository,
    TransactionsRepository,
)
from fireplan.schemas import (
    CashBalanceOut,
    CreateInstrumentsIn,
    ImportBatchOut,
    ImportCommitIn,
    ImportCommitOut,
    ImportEffectOut,
    ImportOptions,
    ImportPositionOut,
    ImportPreviewOut,
    ImportRowOut,
    InstrumentMappingIn,
    InstrumentSuggestionOut,
    MappedInstrumentOut,
    UnmappedInstrumentOut,
    format_decimal,
)
from fireplan.schemas.imports import ImportFileOut

router = APIRouter(prefix="/imports", tags=["imports"])

_422 = status.HTTP_422_UNPROCESSABLE_CONTENT
MAX_FILES = 20  # per import batch
# An upload request: MAX_FILES files of MAX_BYTES each, plus form overhead. Refused (413) while
# the body streams in, before it's buffered.
MAX_UPLOAD_BODY = MAX_FILES * imp.MAX_BYTES + 1024 * 1024
_SOURCE_LABELS = {
    imp.ImportSource.GENERIC_CSV: "generic CSV",
    imp.ImportSource.AJBELL: "AJ Bell transactions",
    imp.ImportSource.AJBELL_PORTFOLIO: "AJ Bell holdings",
    imp.ImportSource.HL: "HL transactions",
    imp.ImportSource.HL_PORTFOLIO: "HL holdings",
    imp.ImportSource.IBKR: "IBKR Flex XML",
}
_EDITABLE = (ImportStatus.STAGED, ImportStatus.UNDONE)
_HIDDEN_KEYS = ("parse_error", "ignored", "link", "reverses", "listing", "cash_fee")
_CATALOGUE_CANDIDATES = [
    matching.Candidate(e.name, e.currency, e.isin, catalogue_ticker=e.ticker)
    for e in catalogue.CATALOGUE
]


async def _get_batch(
    repo: ImportBatchesRepository,
    batch_id: uuid.UUID,
    *,
    lock: bool = False,
    nowait: bool = False,
) -> ImportBatch:
    """The batch; with `lock`, its row is locked until the transaction ends, so concurrent
    changes to one batch (adding files, committing, re-resolving) run one at a time. Lock the
    batch before its account. With `nowait`, raises `BatchBusy` if it's locked."""
    batch = await (repo.get_locked(batch_id, nowait=nowait) if lock else repo.get(batch_id))
    if batch is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Import not found")
    return batch


def _require_editable(batch: ImportBatch) -> None:
    if batch.status not in _EDITABLE:
        raise HTTPException(status.HTTP_409_CONFLICT, "Undo the import before changing it")


async def _account(db: DbSession, user: CurrentUser, account_id: uuid.UUID) -> Account:
    account = await get_account_or_404(AccountsRepository(db, user.household_id), account_id)
    if account.kind is not AccountKind.LEDGER:
        raise HTTPException(_422, "Imports go into ledger accounts, not manual ones")
    return account


def _source(batch: ImportBatch) -> imp.ImportSource:
    return imp.ImportSource(batch.source)


def _mapping_source(batch: ImportBatch) -> SymbolSource:
    return imp.MAPPING_SOURCE[_source(batch)]


async def stage(
    db: DbSession, batch: ImportBatch, account: Account, options: ImportOptions, lookup: lk.Lookup
) -> None:
    """(Re-)parse the batch's files into staged rows using `options`, then resolve them, looking
    up unmapped instruments online (ADR 0009). Every file must be in the same format; their rows
    are combined (in date order when there are several)."""
    repo = ImportBatchesRepository(db, batch.household_id)
    files = list(await repo.files(batch.id, with_raw=True))
    xml = [ibkr.is_flex_xml(f.raw) for f in files]
    if options.source is imp.ImportSource.IBKR or (options.source is None and any(xml)):
        # When no file is Flex XML, the parser's own message (for the first file) says so.
        if any(xml) and not all(xml):
            raise HTTPException(
                _422, _mixed(files, ["IBKR Flex XML" if x else "not Flex XML" for x in xml])
            )
        per_file = await _ibkr_statements(db, batch, account, files)
    else:
        per_file = _parse_tables(batch, account, options, files)
    if len(files) > 1 and _is_snapshot(batch):
        raise HTTPException(
            _422, "A portfolio export is a snapshot of one day: import one file at a time"
        )
    combined = [(f, p) for f, rows in per_file for p in rows]
    if len(combined) > imp.MAX_ROWS:
        what = "The files have" if len(files) > 1 else "The statement has"
        if _source(batch) is not imp.ImportSource.IBKR and len(files) == 1:
            what = "The file has"
        raise HTTPException(_422, f"{what} more than {imp.MAX_ROWS:,} rows")
    if len(files) > 1:
        timed = _source(batch) is imp.ImportSource.IBKR
        combined.sort(key=lambda fp: _combined_order(fp[1], timed=timed))  # stable: file order
        if timed:
            ibkr.net_reversed_fees(p for _, p in combined)
    await repo.clear_rows(batch.id)
    for n, (f, p) in enumerate(combined, start=1):
        data = dict(p.data)
        if p.error:
            data["parse_error"] = p.error
        if p.ignored:
            data["ignored"] = p.ignored
        db.add(
            ImportRow(
                household_id=batch.household_id,
                batch_id=batch.id,
                file_id=f.id,
                row_number=n,
                file_row=p.row_number,
                data=data,
                status=ImportRowStatus.IGNORED
                if p.ignored
                else ImportRowStatus.ERROR
                if p.error
                else ImportRowStatus.NEW,
                message=p.ignored or p.error,
            )
        )
    await db.flush()
    await resolve_batch(db, batch)
    await _look_up_unmapped(db, batch, lookup)


def _mixed(files: Sequence[ImportFile], kinds: Sequence[object]) -> str:
    names = ", ".join(f"{f.filename} ({k})" for f, k in zip(files, kinds, strict=True))
    return f"The files must all be in the same format: {names}"


def _combined_order(p: ParsedRow, *, timed: bool) -> tuple[str, bool, str]:
    """Several files' rows by date; on a day, splits first and (IBKR) by execution time, as a
    single statement is sorted. Rows without a date (errors) come first."""
    raw = p.data.get("raw") or {}
    return (
        str(p.data.get("trade_date") or ""),
        p.data.get("type") != TransactionType.SPLIT.value,
        str(raw.get("dateTime", "")) if timed else "",
    )


def _label(files: Sequence[ImportFile], f: ImportFile) -> str:
    """The file's name, with its position when another file of the batch has the same name
    (IBKR downloads often do)."""
    if sum(1 for o in files if o.filename == f.filename) > 1:
        return f"{f.filename} (#{list(files).index(f) + 1})"
    return f.filename


def _in_file(files: Sequence[ImportFile], f: ImportFile, message: str) -> str:
    """`message`, naming the file when the batch has several."""
    return f"{_label(files, f)}: {message}" if len(files) > 1 else message


async def _ibkr_statements(
    db: DbSession, batch: ImportBatch, account: Account, files: Sequence[ImportFile]
) -> list[tuple[ImportFile, list[ParsedRow]]]:
    """Each file's statement for this account (ADR 0008: routed by the IBKR account ID). An
    account without one takes the ID of single-statement files, all for one IBKR account, if
    no other account has it. Each statement's positions and cash are kept on the batch for the
    preview."""
    parsed: list[tuple[ImportFile, list[ibkr.Statement]]] = []
    for f in files:
        try:
            statements = ibkr.parse(f.raw)
        except imp.ImportFileError as exc:
            raise HTTPException(_422, _in_file(files, f, str(exc))) from exc
        ids = [s.account_id for s in statements]
        if len(set(ids)) < len(ids):
            raise HTTPException(
                _422,
                _in_file(
                    files, f, "This file has more than one statement for the same IBKR account"
                ),
            )
        parsed.append((f, statements))
    all_ids = sorted({s.account_id for _, statements in parsed for s in statements})
    # Lock the account, so two first uploads into it can't claim different IBKR IDs. NO KEY
    # UPDATE doesn't conflict with the KEY SHARE locks of rows referencing the account (the
    # new batch), which would deadlock two uploads.
    await db.refresh(account, ["broker_account_id"], with_for_update={"key_share": True})
    wanted = account.broker_account_id
    if wanted is None:
        if len(all_ids) > 1:
            several = "These files have" if len(files) > 1 else "This file has"
            raise HTTPException(
                _422,
                f"{several} statements for several IBKR accounts ({', '.join(all_ids)}). Set "
                "the IBKR account ID on this account first.",
            )
        wanted = all_ids[0]
        other = await AccountsRepository(db, batch.household_id).get_by_broker_account_id(wanted)
        if other is not None:
            raise HTTPException(
                _422, f"This statement is for IBKR account {wanted}, which is '{other.name}'."
            )
        account.broker_account_id = wanted  # remembered with the upload
        try:
            await db.flush()
        except IntegrityError as exc:  # another account took it meanwhile
            await db.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, BROKER_ID_TAKEN) from exc
    out: list[tuple[ImportFile, list[ParsedRow]]] = []
    summaries: list[dict[str, Any]] = []
    for f, statements in parsed:
        statement = next((s for s in statements if s.account_id == wanted), None)
        if statement is None:
            has = ", ".join(s.account_id for s in statements)
            raise HTTPException(
                _422,
                _in_file(
                    files,
                    f,
                    f"This file has no statement for this account's IBKR ID {wanted} (it has "
                    f"{has}).",
                ),
            )
        out.append((f, statement.rows))
        summaries.append({**statement.summary(), "file": _label(files, f)})
    batch.source = imp.ImportSource.IBKR.value
    batch.options = {
        "headers": [],
        "mapping": {},
        "date_format": None,
        # One per file, each compared with the ledger at its own end date.
        "statements": summaries,
        "other_accounts": [i for i in all_ids if i != wanted],
    }
    return out


def _statements(batch: ImportBatch) -> list[dict[str, Any]]:
    """The batch's staged broker statement summaries (batches staged before several files
    were supported have a single `statement`)."""
    options = batch.options or {}
    if "statements" in options:
        return list(options["statements"])
    single = options.get("statement")
    return [single] if single else []


async def check_statement_account(db: DbSession, batch: ImportBatch) -> None:
    """A staged broker statement still belongs to the account: its broker account ID may have
    been changed or cleared since staging. The account stays locked until the commit."""
    statements = _statements(batch)
    if not statements:
        return
    account = await get_account_or_404(AccountsRepository(db, batch.household_id), batch.account_id)
    await db.refresh(account, ["broker_account_id"], with_for_update={"key_share": True})
    for statement in statements:
        if account.broker_account_id != statement.get("account_id"):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"This statement is for IBKR account {statement.get('account_id')}, but the "
                "account's IBKR ID has changed since it was uploaded. Re-check the file "
                "(change the format and back) or discard it.",
            )


def _parse_tables(
    batch: ImportBatch, account: Account, options: ImportOptions, files: Sequence[ImportFile]
) -> list[tuple[ImportFile, list[ParsedRow]]]:
    """CSV files: a broker export (detected, or `options.source`) or generic CSV, the same for
    every file. A generic CSV mapping (given or detected from the first file) applies to all."""
    prefer = account.provider.integration if account.provider else None
    found: list[tuple[ImportFile, brokers.Table]] = []
    for f in files:
        try:
            found.append((f, brokers.read_table(f.raw, options.source, prefer)))
        except imp.ImportFileError as exc:
            raise HTTPException(_422, _in_file(files, f, str(exc))) from exc
    sources = [t.source for _, t in found]
    if len(set(sources)) > 1:
        raise HTTPException(_422, _mixed(files, [_SOURCE_LABELS.get(s, s.value) for s in sources]))
    source, first = sources[0], found[0][1]
    fmt = brokers.FORMATS.get(source)
    mapping = (options.mapping or imp.detect_mapping(first.headers)) if fmt is None else {}
    out: list[tuple[ImportFile, list[ParsedRow]]] = []
    for f, table in found:
        if fmt is None:
            unknown = [h for h in mapping.values() if h not in table.headers]
            if unknown:
                raise HTTPException(_422, _in_file(files, f, f"No column named {unknown[0]!r}"))
            parsed = imp.parse_rows(
                table.headers,
                table.rows,
                mapping,
                date_format=options.date_format,
                default_currency=account.currency,
            )
        else:
            if not fmt.matches(table.headers):
                raise HTTPException(
                    _422, _in_file(files, f, f"This file isn't in the {source.value} format")
                )
            parsed = fmt.parse(table.headers, table.rows, table.preamble)
        out.append((f, parsed))
    batch.source = source.value
    batch.options = {
        "headers": first.headers,
        "mapping": {k.value: v for k, v in mapping.items()},
        "date_format": options.date_format if fmt is None else None,
    }
    return out


async def price_new_instruments(db: DbSession, batch: ImportBatch, http: httpx.AsyncClient) -> None:
    """Recent closes for the batch's Yahoo-priced instruments that have no prices yet (just
    created, typically), so the preview values them at a market price rather than the last
    trade price. Best effort; committed. Call after the batch's changes are committed."""
    rows = await ImportBatchesRepository(db, batch.household_id).rows(batch.id)
    ids = {r.instrument_id for r in rows if r.instrument_id}
    if not ids:
        return
    instruments = [
        i for i in await InstrumentsRepository(db, batch.household_id).list() if i.id in ids
    ]
    await price_new(db, http, batch.household_id, instruments)


def _exchange_ticker(u: UnmappedInstrumentOut) -> str | None:
    """The row's exchange ticker when it's an identifier (an LSE ticker, as AJ Bell gives)."""
    return u.ticker if u.ticker and imp.yahoo_symbol(u.ticker, u.exchange) else None


def _query_for(u: UnmappedInstrumentOut) -> str | None:
    """What to search online for an unmapped key: its ISIN, else its exchange ticker, else a
    bare symbol, else its name."""
    if u.isin:
        return lk.isin_query(u.isin)
    if ticker := _exchange_ticker(u):
        return lk.ticker_query(ticker)
    if u.symbol and not u.name:
        return lk.ticker_query(u.symbol)
    name = u.name or u.symbol
    return (lk.clean_name(name) or None) if name else None


def _catalogue_knows(u: UnmappedInstrumentOut) -> bool:
    """Identifiers the built-in catalogue already covers (suggested and created as before)."""
    if u.isin:
        return catalogue.find(isin=u.isin) is not None
    ticker = _exchange_ticker(u)
    return bool(ticker and catalogue.find(ticker=ticker))


def _online_matches(u: UnmappedInstrumentOut, hits: Sequence[lk.Hit]) -> list[tuple[lk.Hit, int]]:
    """Online listings for `u`, best first, with a 0-100 score: identifiers need an exact match
    (LSE sterling lines first); names are scored like other suggestions, keeping LSE listings
    when there are any good ones."""
    if u.isin:
        same = lk.exact(hits, isin=u.isin)
        return [(h, 100) for h in sorted(lk.rank(same), key=lambda h: not _fits(h, u.currency))]
    if ticker := _exchange_ticker(u):
        return [(h, 100) for h in lk.rank(lk.exact(hits, ticker=ticker))]
    if u.symbol and not u.name:
        return [(h, 90) for h in lk.rank(h for h in hits if h.ticker.upper() == u.symbol.upper())]
    name = u.name or u.symbol
    if not name:
        return []
    candidates = [matching.Candidate(h.name, h.currency, h.isin) for h in hits]
    # Token rarity across the catalogue too, so a handful of similar hits still weigh well.
    idf = matching.weights([*candidates, *_CATALOGUE_CANDIDATES])
    scored = [(h, matching.score(name, c, idf)) for h, c in zip(hits, candidates, strict=True)]
    good = [(h, s) for h, s in scored if s >= matching.MIN_SCORE]
    if any(h.is_lse for h, _ in good):
        good = [(h, s) for h, s in good if h.is_lse]
    order = {id(h): i for i, h in enumerate(lk.rank(h for h, _ in good))}
    return sorted(good, key=lambda hs: (-hs[1], order[id(hs[0])]))


def _fits(hit: lk.Hit, currency: str | None) -> bool:
    if hit.currency is None or currency is None:
        return True
    return hit.currency == currency or {hit.currency, currency} <= lk.STERLING


async def _look_up_unmapped(db: DbSession, batch: ImportBatch, lookup: lk.Lookup) -> None:
    """On upload or re-staging: one online lookup per unmapped key (filling the cache the
    preview's suggestions read), and auto-mapping of identifiers (ISIN or exchange ticker) with
    exactly one LSE listing in GBP/GBX (ADR 0009). Names are never mapped automatically."""
    if not lookup.enabled:
        return
    rows = list(await ImportBatchesRepository(db, batch.household_id).rows(batch.id))
    unmapped = _unmapped(rows)
    queries = {
        key: q
        for key, u in unmapped.items()
        if key and not _catalogue_knows(u) and (q := _query_for(u))
    }
    if not queries:
        return
    found = await lookup.search_many(queries.values())
    repo = InstrumentsRepository(db, batch.household_id)
    mapped = False
    for key, q in queries.items():
        u = unmapped[key]
        if not (u.isin or _exchange_ticker(u)):
            continue
        hit = lk.single_lse_sterling(lk.exact(found[q], isin=u.isin, ticker=_exchange_ticker(u)))
        if hit is None:
            continue
        hit = await lookup.with_currency(hit)
        if hit.currency not in lk.STERLING:
            continue
        instrument, _ = await creation.from_hit(repo, hit)
        if not u.isin or instrument.isin != u.isin:
            await _remember(db, batch, key, instrument.id)
        mapped = True
    if mapped:
        await db.flush()
        await resolve_batch(db, batch)


def _is_snapshot(batch: ImportBatch) -> bool:
    return _source(batch) in imp.SNAPSHOT_SOURCES


async def _mappings(db: DbSession, batch: ImportBatch) -> dict[str, uuid.UUID]:
    """Remembered key -> instrument mappings for the batch's kind of file."""
    return dict(
        (
            await db.execute(
                select(InstrumentSymbol.symbol, InstrumentSymbol.instrument_id).where(
                    InstrumentSymbol.household_id == batch.household_id,
                    InstrumentSymbol.source == _mapping_source(batch),
                )
            )
        ).all()
    )


async def resolve_batch(db: DbSession, batch: ImportBatch) -> list[ImportRow]:
    household_id = batch.household_id
    repo = ImportBatchesRepository(db, household_id)
    rows = list(await repo.rows(batch.id))
    instruments = await InstrumentsRepository(db, household_id).list()
    index = imp.InstrumentIndex.build(instruments, await _mappings(db, batch))
    parsed = [(r.data, r.data.get("parse_error")) for r in rows]
    if _is_snapshot(batch):
        ledger = await load_ledger(db, household_id, account_ids=[batch.account_id])
        resolutions = snapshot.resolve(
            parsed,
            account_id=batch.account_id,
            index=index,
            transactions=ledger.transactions[batch.account_id],
            valuer=ledger.valuer,
        )
    else:
        txs = TransactionsRepository(db, household_id)
        resolutions = imp.resolve(
            parsed,
            account_id=batch.account_id,
            index=index,
            existing_hashes=await txs.dedupe_counts(batch.account_id),
            existing_external_ids=await txs.external_ids(batch.account_id),
            files=[r.file_id for r in rows],
        )
    for row, res in zip(rows, resolutions, strict=True):
        row.status = res.status
        row.message = res.message
        row.instrument_id = res.instrument_id
        row.dedupe_hash = res.dedupe_hash
    if batch.origin is ImportOrigin.SYNC and batch.status in _EDITABLE:
        await _hold_removed(db, batch, rows)
    await db.flush()
    return rows


HELD_MESSAGE = (
    "This row was in an import you undid. Committing adds it back; skipping leaves it out for good."
)


async def _hold_removed(db: DbSession, batch: ImportBatch, rows: Sequence[ImportRow]) -> None:
    """Holds a staged (or undone) sync import's new rows that were in another import of the
    account the user undid (or undid and discarded) (issue #13). Only the user's commit can add
    them back."""
    new = [r for r in rows if r.status is ImportRowStatus.NEW]
    if not new:
        return
    repo = ImportBatchesRepository(db, batch.household_id)
    removed = _row_keys(
        await repo.row_data(
            batch.account_id,
            batch.source,
            batch_status=ImportStatus.UNDONE,
            row_statuses=(ImportRowStatus.NEW, ImportRowStatus.HELD),
            exclude=batch.id,
        )
    )
    removed |= await SyncHoldsRepository(db, batch.household_id).hashes(batch.account_id)
    for r in new:
        if ibkr.row_key(r.data) in removed:
            r.status = ImportRowStatus.HELD
            r.message = HELD_MESSAGE


def _row_keys(data: Iterable[dict[str, Any]]) -> set[str]:
    return {k for d in data if (k := ibkr.row_key(d))}


async def _batch_out(
    db: DbSession,
    batch: ImportBatch,
    rows: Sequence[ImportRow] | None = None,
    *,
    counted: tuple[dict[ImportRowStatus, int], dict[uuid.UUID, int]] | None = None,
) -> ImportBatchOut:
    """The batch's summary, from its loaded `rows` or from `counted` (status and per-file row
    counts), else counted in the database. Rows dropped when a sync import was committed are
    still counted."""
    repo = ImportBatchesRepository(db, batch.household_id)
    count = await db.scalar(
        select(func.count())
        .select_from(Transaction)
        .where(
            Transaction.household_id == batch.household_id,
            Transaction.import_batch_id == batch.id,
        )
    )
    if rows is not None:
        counts: Counter[ImportRowStatus] = Counter(r.status for r in rows)
        per_file: Counter[uuid.UUID] = Counter(r.file_id for r in rows)
    else:
        if counted is None:
            by_batch, by_file = await repo.counts([batch.id])
            counted = (by_batch[batch.id], by_file)
        counts, per_file = Counter(counted[0]), Counter(counted[1])
    options = batch.options or {}
    for status_name, n in (options.get("dropped") or {}).items():
        counts[ImportRowStatus(status_name)] += int(n)
    for file_id, n in (options.get("dropped_files") or {}).items():
        per_file[uuid.UUID(file_id)] += int(n)
    files = await repo.files(batch.id)
    return ImportBatchOut(
        id=batch.id,
        account_id=batch.account_id,
        source=_source(batch),
        filename=batch.filename,
        files=[ImportFileOut(id=f.id, filename=f.filename, rows=per_file[f.id]) for f in files],
        status=batch.status,
        origin=batch.origin,
        created_at=batch.created_at,
        committed_at=batch.committed_at,
        undone_at=batch.undone_at,
        counts={s: counts.get(s, 0) for s in ImportRowStatus},
        transactions=int(count or 0),
        sync_note=_sync_note(batch, counts),
    )


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _sync_note(batch: ImportBatch, counts: Counter[ImportRowStatus]) -> str | None:
    """Why a staged sync import is waiting, from its rows as they resolve now (and any other
    reason the sync gave)."""
    if batch.origin is not ImportOrigin.SYNC or batch.status is not ImportStatus.STAGED:
        return None
    parts = []
    if n := counts[ImportRowStatus.UNMAPPED]:
        parts.append(f"{_plural(n, 'row has', 'rows have')} unmapped instruments: map them.")
    if n := counts[ImportRowStatus.HELD]:
        parts.append(
            f"{_plural(n, 'row was', 'rows were')} in an import you undid: commit to add them "
            "back, or skip them to leave them out for good."
        )
    if n := counts[ImportRowStatus.ERROR]:
        parts.append(
            f"{_plural(n, 'row has', 'rows have')} errors, which can be skipped (ones skipped "
            "before don't hold up syncs)."
        )
    note = (batch.options or {}).get("sync_note")
    if note:
        parts.insert(0, note)
    return " ".join(parts) or None


def _suggestions(
    name: str | None, candidates: list[matching.Candidate]
) -> list[InstrumentSuggestionOut]:
    if not name:
        return []
    return [
        InstrumentSuggestionOut(
            source="household" if s.candidate.instrument_id else "catalogue",
            instrument_id=s.candidate.instrument_id,
            catalogue_ticker=s.candidate.catalogue_ticker,
            name=s.candidate.name,
            currency=s.candidate.currency,
            isin=s.candidate.isin,
            score=s.score,
        )
        for s in matching.suggest(name, candidates)
    ]


MAX_ONLINE_SUGGESTIONS = 3


def _online_suggestions(
    u: UnmappedInstrumentOut,
    matches: Sequence[tuple[lk.Hit, int]],
    instruments: Sequence[Instrument],
) -> list[InstrumentSuggestionOut]:
    """Online listings as suggestions. A listing the household already has (same symbol, or
    ISIN and currency) or the catalogue knows is offered as that instead, once."""
    by_symbol = {
        (s.source, s.symbol.upper()): i
        for i in instruments
        for s in i.symbols
        if s.source in (SymbolSource.YAHOO, SymbolSource.EODHD)
    }
    by_isin = {(i.isin, i.currency): i for i in instruments if i.isin}
    seen_ids = {s.instrument_id for s in u.suggestions if s.instrument_id}
    seen_tickers = {s.catalogue_ticker for s in u.suggestions if s.catalogue_ticker}
    out: list[InstrumentSuggestionOut] = []
    online = 0
    for hit, score in matches:
        held = (
            by_symbol.get((SymbolSource.YAHOO, (hit.yahoo_symbol or "").upper()))
            or by_symbol.get((SymbolSource.EODHD, (hit.eodhd_symbol or "").upper()))
            or (by_isin.get((hit.isin, hit.currency)) if hit.isin and hit.currency else None)
        )
        entry = creation.catalogue_entry(hit)
        if held is None and entry is not None:
            held = by_isin.get((entry.isin, entry.currency))
        if held is not None:
            if held.id not in seen_ids:
                seen_ids.add(held.id)
                out.append(
                    InstrumentSuggestionOut(
                        source="household",
                        instrument_id=held.id,
                        catalogue_ticker=None,
                        name=held.name,
                        currency=held.currency,
                        isin=held.isin,
                        score=score,
                    )
                )
            continue
        if entry is not None:
            if entry.ticker not in seen_tickers:
                seen_tickers.add(entry.ticker)
                out.append(
                    InstrumentSuggestionOut(
                        source="catalogue",
                        instrument_id=None,
                        catalogue_ticker=entry.ticker,
                        name=entry.name,
                        currency=entry.currency,
                        isin=entry.isin,
                        score=score,
                    )
                )
            continue
        if online >= MAX_ONLINE_SUGGESTIONS:
            continue
        online += 1
        out.append(
            InstrumentSuggestionOut(
                source="online",
                instrument_id=None,
                catalogue_ticker=None,
                name=hit.name,
                currency=hit.currency,
                isin=hit.isin,
                score=score,
                provider=hit.provider,
                symbol=hit.symbol,
                ticker=hit.ticker,
                exchange=hit.exchange,
                kind=hit.kind,
            )
        )
    return out


def _cash_out(cash: dict[str, Decimal], valuer: Valuer, on: date) -> list[CashBalanceOut]:
    return [
        CashBalanceOut(currency=c, amount=a, amount_base=valuer.to_base(a, c, on))
        for c, a in sorted(cash.items())
        if a
    ]


def _planned(
    batch: ImportBatch,
    rows: Sequence[ImportRow],
    instruments: dict[uuid.UUID, Instrument],
    ledger: HouseholdLedger,
    *,
    with_held: bool = False,
) -> list[tuple[ImportRow, imp.PlannedTx]]:
    """What committing adds to the ledger, for each new row (used by the preview and commit).
    `with_held`: held rows too, as a commit that doesn't skip them adds them."""
    out: list[tuple[ImportRow, imp.PlannedTx]] = []
    transactions = ledger.transactions[batch.account_id]
    planned_statuses = (
        (ImportRowStatus.NEW, ImportRowStatus.HELD) if with_held else (ImportRowStatus.NEW,)
    )
    for r in rows:
        if r.status not in planned_statuses:
            continue
        d: dict[str, Any] = r.data
        if _is_snapshot(batch):
            planned, _ = snapshot.plan(
                d, r.instrument_id, transactions, ledger.valuer, _row_price(r, instruments)
            )
            if planned is not None:
                out.append((r, planned))
            continue
        instrument = instruments.get(r.instrument_id) if r.instrument_id else None
        out.append(
            (
                r,
                imp.PlannedTx(
                    type=TransactionType(d["type"]),
                    trade_date=date.fromisoformat(d["trade_date"]),
                    instrument_id=r.instrument_id,
                    quantity=Decimal(d["quantity"]) if d.get("quantity") else None,
                    amount=Decimal(d["amount"]),
                    currency=d["currency"],
                    price=_price_for_instrument(d, instrument),
                    description=d.get("description") or d.get("name"),
                    external_id=d.get("external_id"),
                    link=d.get("link"),
                    execution_order=d.get("execution_order"),
                ),
            )
        )
    return out


async def _ledger_for(
    db: DbSession, batch: ImportBatch, rows: Sequence[ImportRow]
) -> HouseholdLedger:
    """The account's ledger (to today), with prices and FX for the batch's instruments too."""
    return await load_ledger(
        db,
        batch.household_id,
        account_ids=[batch.account_id],
        until=date.today(),
        extra_instruments={r.instrument_id for r in rows if r.instrument_id},
        extra_currencies={c for r in rows if isinstance(c := r.data.get("currency"), str)},
    )


def _tx_row(p: imp.PlannedTx) -> TxRow:
    return TxRow(
        p.type,
        p.trade_date,
        p.instrument_id,
        p.quantity,
        p.amount,
        p.currency,
        p.price,
        p.book_cost,
        p.execution_order,
    )


def _effect(
    batch: ImportBatch,
    rows: Sequence[ImportRow],
    planned: Sequence[tuple[ImportRow, imp.PlannedTx]],
    ledger: HouseholdLedger,
    notes: Sequence[str],
) -> ImportEffectOut:
    """The account now vs after committing the batch's new rows (same valuation as the account
    page: latest prices on or before today)."""
    today = date.today()
    extra = [_tx_row(p) for _, p in planned]
    # "Now" is valued exactly as on the account page; "after" also uses the staged trade prices.
    valuer = ledger.valuer
    existing = ledger.transactions[batch.account_id]
    combined = [*existing, *extra]
    valuer_after = replace(valuer, prices=valuer.prices.with_trades(combined))
    before = replay(existing, valuer, until=today)
    after = replay(combined, valuer_after, until=today)
    value_before = value_state(before, valuer, today)
    value_after = value_state(after, valuer_after, today)

    def name(iid: uuid.UUID) -> str:
        inst = ledger.instruments.get(iid)
        return inst.name if inst else "an instrument"

    touched = {t.instrument_id for t in extra if t.instrument_id}
    ids = touched | {
        iid for state in (before, after) for iid, p in state.positions.items() if p.quantity
    }
    positions: list[ImportPositionOut] = []
    warnings: list[str] = list(notes)
    left_out = sum(r.status in (ImportRowStatus.ERROR, ImportRowStatus.UNMAPPED) for r in rows)
    if left_out:
        warnings.append(
            f"{left_out} row{'s' if left_out != 1 else ''} with errors or unmapped instruments "
            "aren't included."
        )
    held = sum(r.status is ImportRowStatus.HELD for r in rows)
    if held:
        warnings.append(
            f"{_plural(held, 'row is', 'rows are')} from an import you undid. They're included "
            "above, as committing adds them back; skipping them leaves them out for good."
        )
    for iid in ids:
        pos_after = after.positions.get(iid)
        q_before = before.positions[iid].quantity if iid in before.positions else Decimal(0)
        q_after = pos_after.quantity if pos_after else Decimal(0)
        value: Decimal | None = Decimal(0)
        priced_by: Literal["market", "trade", "book_cost"] | None = None
        quote = valuer_after.prices.quote(iid, today) if q_after else None
        if q_after:
            value = valuer_after.units_value(iid, q_after, today)[0]
            if value is None or quote is None:
                priced_by = "book_cost"
                if value is None and pos_after:
                    value = pos_after.cost_base  # book cost, as in the total
            else:
                priced_by = "trade" if quote.estimated else "market"
        positions.append(
            ImportPositionOut(
                instrument_id=iid,
                quantity_before=q_before,
                quantity_after=q_after,
                value_after_base=value,
                priced_by=priced_by,
                price_date=quote.price_date if quote and priced_by != "book_cost" else None,
            )
        )
        if priced_by == "trade" and quote:
            warnings.append(
                f"{name(iid)} has no market price yet, so it's valued at its last trade price "
                f"({quote.price_date:%d %b %Y}). Prices are fetched by the next refresh."
            )
        if q_after < 0:
            warnings.append(
                f"{name(iid)}: the account would hold {format_decimal(q_after)} units. More "
                "units are sold than bought; an earlier export may be missing."
            )
        if f"price:{iid}" in value_after.missing:
            warnings.append(f"{name(iid)} has no price yet, so it's valued at book cost.")
    # A holdings file's cash is the broker's own figure, negative or not.
    if after.cash_from is not None and not _is_snapshot(batch):
        for currency, amount in sorted(after.cash.items()):
            if amount < 0:
                warnings.append(
                    f"{currency} cash would be negative ({format_decimal(amount)}): deposits or "
                    "income may be missing, or set the cash balance on the account."
                )
    positions.sort(key=lambda p: (-(p.value_after_base or Decimal(0)), name(p.instrument_id)))
    return ImportEffectOut(
        as_of=today,
        base_currency=ledger.base,
        value_before=value_before.total,
        value_after=value_after.total,
        estimated=value_before.estimated or value_after.estimated,
        cash_before=_cash_out(before.cash, valuer, today),
        cash_after=_cash_out(after.cash, valuer_after, today),
        cash_tracked_from_after=after.cash_from,
        positions=positions,
        warnings=warnings,
    )


def _ticker_suggestion(u: UnmappedInstrumentOut) -> InstrumentSuggestionOut | None:
    """A catalogue line with the row's exchange ticker (an identifier, so a certain match)."""
    if not imp.yahoo_symbol(u.ticker, u.exchange):
        return None
    entry = catalogue.find(ticker=u.ticker)
    if entry is None:
        return None
    return InstrumentSuggestionOut(
        source="catalogue",
        instrument_id=None,
        catalogue_ticker=entry.ticker,
        name=entry.name,
        currency=entry.currency,
        isin=entry.isin,
        score=100,
    )


def _unmapped(
    rows: Sequence[ImportRow], keys: set[str] | None = None
) -> dict[str, UnmappedInstrumentOut]:
    """Unmapped keys, or (with `keys`) those keys whatever their rows resolved to."""
    unmapped: dict[str, UnmappedInstrumentOut] = {}
    for r in rows:
        key = imp.instrument_key(r.data) or ""
        if keys is None and r.status is not ImportRowStatus.UNMAPPED:
            continue
        if keys is not None and (key not in keys or r.status is ImportRowStatus.IGNORED):
            continue
        entry = unmapped.get(key)
        if entry is None:
            unmapped[key] = UnmappedInstrumentOut(
                key=key,
                isin=r.data.get("isin"),
                symbol=r.data.get("symbol"),
                name=r.data.get("name"),
                ticker=r.data.get("ticker"),
                exchange=r.data.get("exchange"),
                currency=r.data.get("price_currency") or r.data.get("currency"),
                rows=1,
                suggestions=[],
                create_default=False,
            )
        else:
            entry.rows += 1
    return unmapped


async def _with_suggestions(
    db: DbSession,
    batch: ImportBatch,
    unmapped: dict[str, UnmappedInstrumentOut],
    lookup: lk.Lookup,
) -> dict[str, list[tuple[lk.Hit, int]]]:
    """Fills each key's suggestions and `create_default`. Returns the online matches per key
    (from `lookup`: pass a cache-only one where no provider should be called)."""
    instruments = await InstrumentsRepository(db, batch.household_id).list()
    if any(u.isin is None for u in unmapped.values()):
        candidates = matching.candidates(
            [(i.id, i.name, i.currency, i.isin) for i in instruments],
            [(e.ticker, e.name, e.currency, e.isin) for e in catalogue.CATALOGUE],
        )
        for u in unmapped.values():
            if u.isin is None:
                u.suggestions = _suggestions(u.name or u.symbol, candidates)
                by_ticker = _ticker_suggestion(u)
                if by_ticker:
                    u.suggestions = [by_ticker] + [
                        s for s in u.suggestions if s.catalogue_ticker != by_ticker.catalogue_ticker
                    ]
    queries = {
        key: q for key, u in unmapped.items() if not _catalogue_knows(u) and (q := _query_for(u))
    }
    found = await lookup.search_many(queries.values()) if queries else {}
    matches: dict[str, list[tuple[lk.Hit, int]]] = {}
    for key, q in queries.items():
        u = unmapped[key]
        matches[key] = _online_matches(u, found.get(q, []))
        u.suggestions = [*u.suggestions, *_online_suggestions(u, matches[key], instruments)]
    for u in unmapped.values():
        # The one-click "create instruments" covers identifiers and names nothing resembles;
        # a name with suggestions might be one of them, so it's created only on request.
        u.create_default = bool(
            u.isin or imp.yahoo_symbol(u.ticker, u.exchange) or not u.suggestions
        )
    return matches


def _row_price(r: ImportRow, instruments: dict[uuid.UUID, Instrument]) -> Decimal | None:
    if r.instrument_id is None or r.instrument_id not in instruments:
        return None
    return _price_for_instrument(r.data, instruments[r.instrument_id])


def _mapped(
    rows: Sequence[ImportRow],
    mappings: dict[str, uuid.UUID],
    instruments: dict[uuid.UUID, Instrument],
    ledger: HouseholdLedger | None,
    account_id: uuid.UUID,
) -> tuple[list[MappedInstrumentOut], list[str]]:
    """Names (symbols, ISINs) this file resolved to instruments, so a mapping can be changed,
    with a warning where the rows' prices don't fit the instrument."""
    mapped: dict[str, MappedInstrumentOut] = {}
    observed: dict[str, tuple[uuid.UUID, list[tuple[date, Decimal]]]] = {}
    warnings: list[str] = []
    for r in rows:
        key = imp.instrument_key(r.data)
        if r.instrument_id is None or not key or r.status is ImportRowStatus.IGNORED:
            continue
        entry = mapped.get(key)
        if entry is None:
            entry = mapped[key] = MappedInstrumentOut(
                key=key,
                instrument_id=r.instrument_id,
                rows=1,
                remembered=key in mappings,
                warning=None,
            )
            observed[key] = (r.instrument_id, [])
        else:
            entry.rows += 1
        # The file's exchange ticker contradicts the instrument's price symbol: certainly wrong.
        file_symbol = imp.yahoo_symbol(r.data.get("ticker"), r.data.get("exchange"))
        inst = instruments.get(r.instrument_id)
        inst_symbol = inst.symbol_for(SymbolSource.YAHOO) if inst else None
        if (
            inst
            and file_symbol
            and inst_symbol
            and file_symbol.upper() != inst_symbol.upper()
            and entry.warning is None
        ):
            entry.warning = (
                f"'{key}' has the ticker {r.data.get('exchange')}:{r.data.get('ticker')}, but "
                f"it's mapped to {inst.name} ({inst_symbol}). Change the mapping."
            )
            warnings.append(entry.warning)
        price = _row_price(r, instruments)
        if price is not None and r.data.get("trade_date"):
            observed[key][1].append((date.fromisoformat(r.data["trade_date"]), price))

    if ledger is not None:
        trade_prices: dict[uuid.UUID, list[Decimal]] = {}
        for t in ledger.transactions[account_id]:
            if t.instrument_id and t.price:
                trade_prices.setdefault(t.instrument_id, []).append(t.price)
        found = price_check.mismatches(
            observed, market_close=ledger.valuer.prices.market_close, trade_prices=trade_prices
        )
        for m in found:
            if mapped[m.key].warning is not None:
                continue
            inst = instruments[m.instrument_id]

            def money(v: Decimal, currency: str = inst.currency) -> str:
                return f"{v.quantize(Decimal('0.01')):,} {currency}"

            if m.against == "names":
                text = (
                    f"Rows for '{m.key}' are priced around {money(m.typical)}, but other names "
                    f"mapped to {inst.name} around {money(m.reference)}. One of these mappings "
                    "is probably wrong."
                )
            else:
                what = "market price" if m.against == "market" else "other trades"
                text = (
                    f"Rows for '{m.key}' are priced around {money(m.typical)}, but {inst.name}'s "
                    f"{what} are around {money(m.reference)}. Check that mapping."
                )
            mapped[m.key].warning = text
            warnings.append(text)
    return sorted(mapped.values(), key=lambda m: m.key), warnings


async def _snapshot_notes(db: DbSession, batch: ImportBatch) -> list[str]:
    if not _is_snapshot(batch):
        return []
    others = await ImportBatchesRepository(db, batch.household_id).list_for_account(
        batch.account_id
    )
    pending = [
        b
        for b in others
        if b.id != batch.id
        and b.status is ImportStatus.STAGED
        and imp.ImportSource(b.source) not in imp.SNAPSHOT_SOURCES
    ]
    if not pending:
        return []
    return [
        f"This account has {len(pending)} transaction import"
        f"{'s' if len(pending) != 1 else ''} not committed yet. Commit "
        f"{'them' if len(pending) != 1 else 'it'} first: this file is compared with the ledger "
        "as it is now, so units from those imports would be added twice."
    ]


STATEMENT_CASH_TOLERANCE = Decimal("0.01")


def _statement_notes(
    batch: ImportBatch,
    planned: Sequence[tuple[ImportRow, imp.PlannedTx]],
    ledger: HouseholdLedger,
    instruments: dict[uuid.UUID, Instrument],
    mappings: dict[str, uuid.UUID],
) -> list[str]:
    """For broker statements with positions and cash (IBKR): where the ledger after committing
    the whole batch would differ from each statement's own figures on its last day."""
    statements = _statements(batch)
    if not statements:
        return []
    notes: list[str] = []
    others: list[str] = (
        (batch.options or {}).get("other_accounts") or statements[0].get("other_accounts") or []
    )
    if others:
        files = "files also have" if len(statements) > 1 else "file also has"
        notes.append(
            f"The {files} statements for IBKR account{'s' if len(others) > 1 else ''} "
            f"{', '.join(others)}. Upload {'them' if len(statements) > 1 else 'it'} into the "
            "fireplan account with that ID as well."
        )
    combined = [*ledger.transactions[batch.account_id], *(_tx_row(p) for _, p in planned)]
    index = imp.InstrumentIndex.build(list(instruments.values()), mappings)
    for info in statements:
        prefix = f"{info['file']}: " if len(statements) > 1 and info.get("file") else ""
        found = _one_statement_notes(info, combined, ledger, instruments, index)
        notes.extend(prefix + n for n in found)
    return notes


def _one_statement_notes(
    info: dict[str, Any],
    combined: list[TxRow],
    ledger: HouseholdLedger,
    instruments: dict[uuid.UUID, Instrument],
    index: imp.InstrumentIndex,
) -> list[str]:
    notes: list[str] = []
    untimed: list[str] = info.get("untimed_days") or []
    if untimed:
        days = ", ".join(f"{date.fromisoformat(d):%d %b %Y}" for d in untimed[:5])
        more = f" and {len(untimed) - 5} more" if len(untimed) > 5 else ""
        notes.append(
            f"Some trades on {days}{more} have no execution time, so their order within the day "
            "(which can change the book cost) is a guess. Add Date/Time to the Flex Query."
        )
    problems: dict[str, str] = info.get("problems") or {}
    for problem in problems.values():
        notes.append(f"{problem}, so it can't be compared with the ledger.")
    if not info.get("to_date"):
        notes.append(
            "The statement has no end date (toDate), so it can't be compared with the ledger."
        )
        return notes
    on = date.fromisoformat(info["to_date"])
    when = f"{on:%d %b %Y}"
    state = replay(combined, ledger.valuer, until=on)

    def name(iid: uuid.UUID) -> str:
        inst = instruments.get(iid)
        return inst.name if inst else "an instrument"

    positions: list[dict[str, Any]] | None = info.get("positions")
    cash: dict[str, str] | None = info.get("cash")
    missing = [
        label
        for label, value in (("Open Positions", positions), ("Cash Report", cash))
        if value is None and label not in problems
    ]
    if missing:
        notes.append(
            f"The statement has no {' or '.join(missing)} section, so it can't be compared "
            "with the ledger. Add the section to the Flex Query."
        )
    # Summed per instrument: two IBKR lines (e.g. listings sharing an ISIN) may be one here.
    reported: dict[uuid.UUID, Decimal] = {}
    for pos in positions or []:
        quantity = Decimal(pos["quantity"])
        iid = index.find(pos)
        if iid is None:
            label = pos.get("ticker") or pos.get("isin") or pos.get("name") or "an instrument"
            notes.append(
                f"IBKR reports {format_decimal(quantity)} units of {label} on {when}, which "
                "isn't matched to an instrument yet."
            )
            continue
        reported[iid] = reported.get(iid, Decimal(0)) + quantity
    for iid, quantity in reported.items():
        held = state.positions[iid].quantity if iid in state.positions else Decimal(0)
        if held != quantity:
            notes.append(
                f"IBKR reports {format_decimal(quantity)} units of {name(iid)} on {when}; the "
                f"ledger would have {format_decimal(held)}."
            )
    for iid, p in state.positions.items():
        if positions is not None and p.quantity and iid not in reported:
            notes.append(
                f"The ledger would hold {format_decimal(p.quantity)} units of {name(iid)} on "
                f"{when}, which IBKR doesn't report."
            )
    if cash is None:
        return notes
    if not state.tracks_cash(on):
        nonzero = sorted(c for c, v in cash.items() if Decimal(v))
        if nonzero:
            figures = ", ".join(f"{c} {format_decimal(Decimal(cash[c]))}" for c in nonzero)
            notes.append(
                f"IBKR reports cash of {figures} on {when}, but the ledger doesn't track this "
                "account's cash yet (no deposits before then). Import earlier statements with "
                "the deposits, or set the cash balance on the account."
            )
        return notes
    for currency in sorted(set(cash) | set(state.cash)):
        theirs = Decimal(cash.get(currency, "0"))
        ours = state.cash.get(currency, Decimal(0))
        # Under a penny is IBKR's sales tax (VAT on fees), which no imported row carries.
        if abs(theirs - ours) >= STATEMENT_CASH_TOLERANCE:
            notes.append(
                f"IBKR reports {currency} cash of {format_decimal(theirs)} on {when}; the "
                f"ledger would have {format_decimal(ours)}."
            )
    return notes


async def _preview(db: DbSession, batch: ImportBatch, lookup: lk.Lookup) -> ImportPreviewOut:
    """The preview. Online suggestions come from the lookup cache only: providers are called on
    upload, re-staging, "create instruments" and explicit searches, never here."""
    rows = list(await ImportBatchesRepository(db, batch.household_id).rows(batch.id))
    options = batch.options or {}
    mapping = {imp.ImportField(k): v for k, v in (options.get("mapping") or {}).items()}
    unmapped = _unmapped(rows)
    await _with_suggestions(db, batch, unmapped, lookup.offline())
    instruments = {i.id: i for i in await InstrumentsRepository(db, batch.household_id).list()}
    ledger = await _ledger_for(db, batch, rows) if batch.status in _EDITABLE else None
    mapped, price_warnings = _mapped(
        rows, await _mappings(db, batch), instruments, ledger, batch.account_id
    )
    effect = None
    if ledger is not None:
        planned = _planned(batch, rows, instruments, ledger, with_held=True)
        notes = [
            *await _snapshot_notes(db, batch),
            *price_warnings,
            *_statement_notes(batch, planned, ledger, instruments, await _mappings(db, batch)),
        ]
        effect = _effect(batch, rows, planned, ledger, notes)
    generic = _source(batch) is imp.ImportSource.GENERIC_CSV
    return ImportPreviewOut(
        batch=await _batch_out(db, batch, rows),
        headers=options.get("headers") or [],
        mapping=mapping,
        date_format=options.get("date_format"),
        missing_fields=[f for f in imp.REQUIRED_FIELDS if f not in mapping] if generic else [],
        rows=[
            ImportRowOut(
                row_number=r.row_number,
                file_id=r.file_id,
                file_row=r.file_row,
                status=r.status,
                message=r.message,
                instrument_id=r.instrument_id,
                data={k: v for k, v in r.data.items() if k not in _HIDDEN_KEYS},
            )
            for r in rows
        ],
        unmapped=sorted(unmapped.values(), key=lambda u: u.key),
        mapped=mapped,
        effect=effect,
    )


def _price_for_instrument(data: dict[str, Any], instrument: Instrument | None) -> Decimal | None:
    """The row's (informational) unit price in the instrument's quote currency. Broker parsers
    say which currency their price column is in; GBP and GBX convert, others are dropped."""
    if not data.get("price"):
        return None
    price = Decimal(data["price"])
    stated = data.get("price_currency")
    if stated is None or instrument is None or stated == instrument.currency:
        return price
    if (stated, instrument.currency) == ("GBP", "GBX"):
        return price * 100
    if (stated, instrument.currency) == ("GBX", "GBP"):
        return (price / 100).quantize(Decimal("0.000001"))
    return None


# --- endpoints ----------------------------------------------------------------------------


@router.get("")
async def list_imports(
    user: CurrentUserDep, db: DbSession, account_id: uuid.UUID | None = None
) -> list[ImportBatchOut]:
    repo = ImportBatchesRepository(db, user.household_id)
    batches = await repo.list_for_account(account_id)
    by_batch, by_file = await repo.counts(b.id for b in batches)
    return [await _batch_out(db, b, counted=(by_batch[b.id], by_file)) for b in batches]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses={404: {}, 409: {}, 413: {}, 422: {}},
    max_body_size=MAX_UPLOAD_BODY,
)
async def upload_import(
    user: CurrentUserDep,
    db: DbSession,
    account_id: Annotated[uuid.UUID, Form()],
    file: Annotated[
        list[UploadFile],
        File(
            description="One or more files of the same format (repeat the field): CSV (UTF-8 "
            f"or Windows-1252) or IBKR Flex XML, max 5 MB each, at most {MAX_FILES}"
        ),
    ],
    lookup: LookupDep,
    http: HttpDep,
    options: Annotated[str | None, Form(description="ImportOptions as JSON")] = None,
) -> ImportPreviewOut:
    """Stages the files for `account_id` and returns one combined preview. Nothing is committed
    yet. The format (a broker export or generic CSV) is detected unless `options.source` is
    given; every file must be in the same one. Rows in several files (overlapping exports) are
    imported once. Unknown instruments are looked up online unless the household turned that
    off (ADR 0009). Yahoo-priced instruments without prices get their recent closes."""
    account = await _account(db, user, account_id)
    try:
        opts = ImportOptions.model_validate(json.loads(options)) if options else ImportOptions()
    except (ValueError, ValidationError) as exc:
        raise HTTPException(_422, "Invalid import options") from exc
    uploads = await _read_uploads(file, already=0)

    repo = ImportBatchesRepository(db, user.household_id)
    batch = await repo.add(
        ImportBatch(
            account_id=account.id,
            source=imp.SOURCE_GENERIC_CSV,
            filename=uploads[0][0],
            status=ImportStatus.STAGED,
            created_by_id=user.id,
        )
    )
    for name, raw in uploads:
        await repo.add_file(batch, name, raw)
    return await _restage(db, batch, account, opts, lookup, http)


async def _read_uploads(files: Sequence[UploadFile], *, already: int) -> list[tuple[str, bytes]]:
    if not files:
        raise HTTPException(_422, "No file was uploaded")
    if already + len(files) > MAX_FILES:
        raise HTTPException(_422, f"An import has at most {MAX_FILES} files")
    out: list[tuple[str, bytes]] = []
    for f in files:
        name = (f.filename or "upload.csv")[:255]
        raw = await f.read(imp.MAX_BYTES + 1)
        if len(raw) > imp.MAX_BYTES:
            raise HTTPException(_422, f"{name} is larger than 5 MB")
        out.append((name, raw))
    return out


async def _restage(
    db: DbSession,
    batch: ImportBatch,
    account: Account,
    options: ImportOptions,
    lookup: lk.Lookup,
    http: httpx.AsyncClient,
) -> ImportPreviewOut:
    """Stages the batch's files and commits, then prices new instruments; the preview."""
    await stage(db, batch, account, options, lookup)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise _conflict(exc) from exc
    await price_new_instruments(db, batch, http)
    return await _preview(db, batch, lookup)


def _conflict(exc: IntegrityError) -> HTTPException:
    """A uniqueness clash while staging: another account took the statement's IBKR ID, or
    (rarely) the import changed meanwhile."""
    if BROKER_ID_INDEX in str(exc.orig):
        return HTTPException(status.HTTP_409_CONFLICT, BROKER_ID_TAKEN)
    return HTTPException(
        status.HTTP_409_CONFLICT, "The import changed meanwhile: reload it and try again"
    )


def _current_options(batch: ImportBatch) -> ImportOptions:
    """The batch's format and generic CSV settings, to re-stage it with other files."""
    saved = batch.options or {}
    mapping = {imp.ImportField(k): v for k, v in (saved.get("mapping") or {}).items()}
    return ImportOptions(
        source=_source(batch), mapping=mapping or None, date_format=saved.get("date_format")
    )


@router.post(
    "/{batch_id}/files",
    responses={404: {}, 409: {}, 413: {}, 422: {}},
    max_body_size=MAX_UPLOAD_BODY,
)
async def add_import_files(
    batch_id: uuid.UUID,
    user: CurrentUserDep,
    db: DbSession,
    file: Annotated[
        list[UploadFile], File(description="More files in the batch's format (repeat the field)")
    ],
    lookup: LookupDep,
    http: HttpDep,
) -> ImportPreviewOut:
    """Adds files to a staged batch and returns the recalculated combined preview. They must
    be in the batch's format."""
    repo = ImportBatchesRepository(db, user.household_id)
    batch = await _get_batch(repo, batch_id, lock=True)
    _require_editable(batch)
    account = await _account(db, user, batch.account_id)
    uploads = await _read_uploads(file, already=len(await repo.files(batch.id)))
    for name, raw in uploads:
        await repo.add_file(batch, name, raw)
    return await _restage(db, batch, account, _current_options(batch), lookup, http)


@router.delete("/{batch_id}/files/{file_id}", responses={404: {}, 409: {}, 422: {}})
async def remove_import_file(
    batch_id: uuid.UUID,
    file_id: uuid.UUID,
    user: CurrentUserDep,
    db: DbSession,
    lookup: LookupDep,
    http: HttpDep,
) -> ImportPreviewOut:
    """Removes a file (and its rows) from a staged batch and returns the recalculated preview.
    The last file can't be removed: discard the import instead."""
    repo = ImportBatchesRepository(db, user.household_id)
    batch = await _get_batch(repo, batch_id, lock=True)
    _require_editable(batch)
    target = await repo.file(batch.id, file_id)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
    remaining = [f for f in await repo.files(batch.id) if f.id != target.id]
    if not remaining:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This is the import's only file: discard the import instead"
        )
    account = await _account(db, user, batch.account_id)
    options = _current_options(batch)
    await repo.delete_file(target)
    batch.filename = remaining[0].filename
    return await _restage(db, batch, account, options, lookup, http)


@router.get("/{batch_id}", responses={404: {}})
async def get_import(
    batch_id: uuid.UUID, user: CurrentUserDep, db: DbSession, lookup: LookupDep
) -> ImportPreviewOut:
    """The preview, re-resolved against the current ledger and instrument mappings. Online
    suggestions come from earlier lookups only."""
    repo = ImportBatchesRepository(db, user.household_id)
    batch = await _get_batch(repo, batch_id)
    if batch.status in _EDITABLE:
        # Re-resolving rewrites the rows: not while another request changes the batch. Then
        # (it may be doing online lookups) the stored rows are shown instead of waiting.
        try:
            batch = await _get_batch(repo, batch_id, lock=True, nowait=True)
        except BatchBusy:
            await db.rollback()
            batch = await _get_batch(repo, batch_id)
        else:
            if batch.status in _EDITABLE:
                await resolve_batch(db, batch)
                await db.commit()
    return await _preview(db, batch, lookup)


@router.put("/{batch_id}/options", responses={404: {}, 409: {}, 422: {}})
async def set_import_options(
    batch_id: uuid.UUID,
    body: ImportOptions,
    user: CurrentUserDep,
    db: DbSession,
    lookup: LookupDep,
    http: HttpDep,
) -> ImportPreviewOut:
    """Re-parses the original file with another format, column mapping or date format.
    Without `source`, the batch keeps its current format."""
    batch = await _get_batch(ImportBatchesRepository(db, user.household_id), batch_id, lock=True)
    _require_editable(batch)
    account = await _account(db, user, batch.account_id)
    if body.source is None:
        body = body.model_copy(update={"source": _source(batch)})
    await stage(db, batch, account, body, lookup)
    await db.commit()
    await price_new_instruments(db, batch, http)
    return await _preview(db, batch, lookup)


@router.post("/{batch_id}/mappings", responses={404: {}, 409: {}, 422: {}})
async def map_instrument(
    batch_id: uuid.UUID,
    body: InstrumentMappingIn,
    user: CurrentUserDep,
    db: DbSession,
    lookup: LookupDep,
    http: HttpDep,
) -> ImportPreviewOut:
    """Remembers that `key` (a symbol, ISIN or name in this kind of import file) means an
    instrument. A catalogue line or online listing is added to the household's instruments
    first if needed (an online one with a guessed asset-class split), with its recent closes."""
    batch = await _get_batch(ImportBatchesRepository(db, user.household_id), batch_id, lock=True)
    _require_editable(batch)
    repo = InstrumentsRepository(db, user.household_id)
    if body.catalogue_ticker is not None:
        entry = catalogue.find(ticker=body.catalogue_ticker)
        if entry is None:
            raise HTTPException(_422, "Unknown catalogue ticker")
        held = await repo.get_by_isin(entry.isin, entry.currency)
        instrument = held[0] if held else None
        if instrument is None:
            instrument = await repo.add(creation.catalogue_instrument(entry, user.household_id))
        instrument_id = instrument.id
    elif body.online is not None:
        hit = await online_hit(lookup, body.online)
        rows = await ImportBatchesRepository(db, user.household_id).rows(batch.id)
        item = _unmapped(rows, {body.key}).get(body.key)
        fallback = (item.currency if item else None) or "GBP"
        instrument, _ = await creation.from_hit(repo, hit, fallback_currency=fallback)
        instrument_id = instrument.id
    else:
        assert body.instrument_id is not None
        if await repo.get(body.instrument_id) is None:
            raise HTTPException(_422, "Unknown instrument")
        instrument_id = body.instrument_id
    await _remember(db, batch, body.key, instrument_id)
    try:
        await db.flush()
        await resolve_batch(db, batch)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Couldn't save the mapping") from exc
    await price_new_instruments(db, batch, http)
    return await _preview(db, batch, lookup)


async def _remember(db: DbSession, batch: ImportBatch, key: str, instrument_id: uuid.UUID) -> None:
    """Saves (or replaces) the mapping of `key` for the batch's kind of file."""
    source = _mapping_source(batch)
    existing = await db.scalar(
        select(InstrumentSymbol).where(
            InstrumentSymbol.household_id == batch.household_id,
            InstrumentSymbol.source == source,
            InstrumentSymbol.symbol == key,
        )
    )
    if existing is None:
        db.add(
            InstrumentSymbol(
                household_id=batch.household_id,
                instrument_id=instrument_id,
                source=source,
                symbol=key,
            )
        )
    else:
        existing.instrument_id = instrument_id
    await db.flush()


async def _instrument_for_name(
    db: DbSession,
    batch: ImportBatch,
    item: UnmappedInstrumentOut,
    matches: Sequence[tuple[lk.Hit, int]],
    lookup: lk.Lookup,
) -> Instrument:
    """A new (or the household's matching) instrument for a key without an ISIN: from the
    catalogue or an existing instrument when the file's exchange ticker is known, else from the
    best online listing, else named after the file (priced from Yahoo when it gives an exchange
    ticker, else manually) with a guessed split."""
    household_id = batch.household_id
    repo = InstrumentsRepository(db, household_id)
    yahoo = imp.yahoo_symbol(item.ticker, item.exchange)
    if yahoo:
        same_symbol = await repo.get_by_symbol(SymbolSource.YAHOO, yahoo)
        if same_symbol is not None:
            return same_symbol
    entry = catalogue.find(ticker=item.ticker) if yahoo and item.ticker else None
    if entry is not None:
        held = await repo.get_by_isin(entry.isin, entry.currency)
        if held:
            return held[0]
        return await repo.add(creation.catalogue_instrument(entry, household_id))
    if matches:
        hit = await lookup.with_currency(matches[0][0])
        instrument, _ = await creation.from_hit(repo, hit, fallback_currency=item.currency or "GBP")
        return instrument
    return await repo.add(
        creation.from_file(
            household_id,
            name=item.name or item.symbol or item.key,
            currency=item.currency or "GBP",
            yahoo_symbol=yahoo,
        )
    )


async def _instrument_for_isin(
    repo: InstrumentsRepository,
    item: UnmappedInstrumentOut,
    matches: Sequence[tuple[lk.Hit, int]],
    lookup: lk.Lookup,
) -> Instrument | None:
    """A new instrument for an ISIN key (None when the household already has that line): the
    catalogue line (in the row's currency if there is one), else the best online listing, else
    named after the file with manual prices and a guessed split."""
    assert item.isin is not None
    entry = catalogue.find(isin=item.isin)
    if entry and item.currency and item.currency in ("GBP", "GBX", "USD", "EUR"):
        # Prefer the catalogue line quoted in the row's currency, if there is one.
        same = [
            e for e in catalogue.CATALOGUE if e.isin == item.isin and e.currency == item.currency
        ]
        entry = same[0] if same else entry
    if entry:
        instrument = creation.catalogue_instrument(entry, repo.household_id)
    elif matches:
        hit = await lookup.with_currency(matches[0][0])
        found, _ = await creation.from_hit(repo, hit, fallback_currency=item.currency or "GBP")
        return found
    else:
        instrument = creation.from_file(
            repo.household_id,
            name=item.name or item.isin,
            currency=item.currency or "GBP",
            isin=item.isin,
        )
    if await repo.get_by_isin(instrument.isin or "", instrument.currency):
        return None
    return await repo.add(instrument)


@router.post("/{batch_id}/instruments", responses={404: {}, 409: {}})
async def create_unmapped_instruments(
    batch_id: uuid.UUID,
    user: CurrentUserDep,
    db: DbSession,
    lookup: LookupDep,
    http: HttpDep,
    body: CreateInstrumentsIn | None = None,
) -> ImportPreviewOut:
    """Creates instruments for unmapped keys (`body.keys`, else those with `create_default`).
    Each is looked up first (ISIN, else exchange ticker, else name; ADR 0009): from the
    catalogue where the ISIN or ticker is known, else from the best online listing, else named
    after the file (Yahoo-priced for exchange tickers, else manually) with a guessed split. Keys
    without an ISIN are remembered as mappings to the new instruments."""
    batch = await _get_batch(ImportBatchesRepository(db, user.household_id), batch_id, lock=True)
    _require_editable(batch)
    rows = list(await ImportBatchesRepository(db, user.household_id).rows(batch.id))
    wanted = set(body.keys) if body and body.keys is not None else None
    unmapped = _unmapped(rows, wanted)
    matches = await _with_suggestions(db, batch, unmapped, lookup)
    repo = InstrumentsRepository(db, user.household_id)
    for item in unmapped.values():
        if wanted is None and not item.create_default:
            continue
        found = matches.get(item.key, [])
        if not item.isin:
            instrument = await _instrument_for_name(db, batch, item, found, lookup)
            await _remember(db, batch, item.key, instrument.id)
            continue
        created = await _instrument_for_isin(repo, item, found, lookup)
        if created is not None and created.isin != item.isin:
            await _remember(db, batch, item.key, created.id)  # an existing line, another ISIN
    try:
        await db.flush()
        await resolve_batch(db, batch)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Couldn't create the instruments") from exc
    await price_new_instruments(db, batch, http)
    return await _preview(db, batch, lookup)


@router.post("/{batch_id}/commit", responses={404: {}, 409: {}})
async def commit_import(
    batch_id: uuid.UUID,
    body: ImportCommitIn,
    user: CurrentUserDep,
    db: DbSession,
    refresh: RefreshDep,
) -> ImportCommitOut:
    """Adds the batch's new rows to the ledger. Duplicates and ignored rows are always
    skipped. Queues a refresh (FX, prices with the full history of newly held instruments,
    then revaluation)."""
    batch = await _get_batch(ImportBatchesRepository(db, user.household_id), batch_id, lock=True)
    _require_editable(batch)
    await check_statement_account(db, batch)
    rows = await resolve_batch(db, batch)
    blocking = blocking_rows(rows)
    if blocking and not body.skip_invalid:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{len(blocking)} rows have errors or unmapped instruments; fix them or skip them",
        )
    if not body.skip_held:
        # Held rows go back in unless skipped; skipped ones stay held, which later syncs remember.
        for r in rows:
            if r.status is ImportRowStatus.HELD:
                r.status, r.message = ImportRowStatus.NEW, None
    try:
        created, prices = await add_to_ledger(db, batch, rows)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The ledger changed while committing; try again"
        ) from exc
    await refresh(user.household_id)
    return ImportCommitOut(
        batch=await _batch_out(db, batch), created=created, prices_recorded=prices
    )


def blocking_rows(rows: Sequence[ImportRow]) -> list[ImportRow]:
    """Rows that keep a batch from committing as a whole: errors and unmapped instruments."""
    return [r for r in rows if r.status in (ImportRowStatus.ERROR, ImportRowStatus.UNMAPPED)]


async def add_to_ledger(
    db: DbSession, batch: ImportBatch, rows: Sequence[ImportRow]
) -> tuple[int, int]:
    """Adds the locked batch's new (resolved) rows to the ledger and marks it committed, without
    committing the session. Returns the transactions created and broker prices saved."""
    instruments = {i.id: i for i in await InstrumentsRepository(db, batch.household_id).list()}
    ledger = await load_ledger(db, batch.household_id, account_ids=[batch.account_id])
    planned = _planned(batch, rows, instruments, ledger)
    repo = TransactionsRepository(db, batch.household_id)
    prices = 0
    links: dict[str, uuid.UUID] = {}
    # The ledger orders a day's transactions by creation time: one microsecond apart keeps an
    # IBKR statement's order within a day (time order, splits first), since a sale before a
    # repurchase changes the pooled cost. Only IBKR rows are in execution order: AJ Bell and
    # HL files list the newest first, so their rows keep one shared time, as before.
    in_order = batch.source == imp.ImportSource.IBKR.value
    created = utcnow()
    for n, (_, p) in enumerate(planned):
        order = {"created_at": created + timedelta(microseconds=n)} if in_order else {}
        await repo.add(
            Transaction(
                account_id=batch.account_id,
                type=p.type,
                trade_date=p.trade_date,
                instrument_id=p.instrument_id,
                quantity=p.quantity,
                price=p.price,
                amount=p.amount,
                currency=p.currency,
                book_cost=p.book_cost,
                description=(p.description or "")[:300] or None,
                external_id=p.external_id,
                dedupe_hash=p.dedupe_hash(batch.account_id),
                execution_order=p.execution_order,
                import_batch_id=batch.id,
                link_id=links.setdefault(p.link, uuid.uuid4()) if p.link else None,
                **order,
            )
        )
    if _is_snapshot(batch):
        prices = await _apply_snapshot_extras(db, batch, rows, instruments)
    if batch.origin is ImportOrigin.SYNC:
        await _drop_unneeded_rows(db, batch, rows)
    batch.status = ImportStatus.COMMITTED
    batch.committed_at = utcnow()
    batch.undone_at = None
    return len(planned), prices


_DROPPED_ON_COMMIT = (ImportRowStatus.DUPLICATE, ImportRowStatus.IGNORED)


async def _drop_unneeded_rows(db: DbSession, batch: ImportBatch, rows: Sequence[ImportRow]) -> None:
    """A synced statement covers a year, so most of its rows are duplicates: once committed,
    only the counts of duplicate and ignored rows are kept (the file itself is kept)."""
    dropped = [r for r in rows if r.status in _DROPPED_ON_COMMIT]
    if not dropped:
        return
    options = dict(batch.options or {})
    statuses = Counter(options.get("dropped") or {})
    statuses.update(r.status.value for r in dropped)
    per_file = Counter(options.get("dropped_files") or {})
    per_file.update(str(r.file_id) for r in dropped)
    options["dropped"], options["dropped_files"] = dict(statuses), dict(per_file)
    batch.options = options
    await ImportBatchesRepository(db, batch.household_id).drop_rows(batch.id, _DROPPED_ON_COMMIT)


async def _apply_snapshot_extras(
    db: DbSession,
    batch: ImportBatch,
    rows: Sequence[ImportRow],
    instruments: dict[uuid.UUID, Instrument],
) -> int:
    """For a committed holdings file: remember names that resolved by ticker (so transaction
    exports map too), and save the broker's prices for manually priced instruments. Returns the
    number of prices saved. Neither is reverted by undo."""
    mappings = await _mappings(db, batch)
    prices = PricesRepository(db, batch.household_id)
    saved = 0
    for r in rows:
        if r.status not in (ImportRowStatus.NEW, ImportRowStatus.DUPLICATE) or not r.instrument_id:
            continue
        key = imp.instrument_key(r.data)
        if key and key not in mappings:
            db.add(
                InstrumentSymbol(
                    household_id=batch.household_id,
                    instrument_id=r.instrument_id,
                    source=_mapping_source(batch),
                    symbol=key,
                )
            )
            mappings[key] = r.instrument_id
        instrument = instruments.get(r.instrument_id)
        price = _row_price(r, instruments)
        if instrument is None or instrument.price_source is not PriceSource.MANUAL or not price:
            continue
        on = date.fromisoformat(r.data["trade_date"])
        existing = await prices.get(instrument.id, on)
        if existing is None:
            await prices.add(
                Price(
                    instrument_id=instrument.id,
                    price_date=on,
                    close=price,
                    source=PriceSource.MANUAL,
                )
            )
        else:
            existing.close, existing.source = price, PriceSource.MANUAL
        saved += 1
    await db.flush()
    return saved


@router.post("/{batch_id}/undo", responses={404: {}, 409: {}})
async def undo_import(
    batch_id: uuid.UUID, user: CurrentUserDep, db: DbSession, revalue: RevaluateDep
) -> ImportBatchOut:
    """Removes every transaction this batch created (including any edited since)."""
    repo = ImportBatchesRepository(db, user.household_id)
    batch = await _get_batch(repo, batch_id, lock=True)
    if batch.status is not ImportStatus.COMMITTED:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only committed imports can be undone")
    await TransactionsRepository(db, user.household_id).delete_batch(batch.id)
    batch.status = ImportStatus.UNDONE
    batch.undone_at = utcnow()
    await db.commit()
    await revalue(user.household_id)
    return await _batch_out(db, batch, list(await repo.rows(batch.id)))


@router.delete("/{batch_id}", status_code=status.HTTP_204_NO_CONTENT, responses={404: {}, 409: {}})
async def discard_import(batch_id: uuid.UUID, user: CurrentUserDep, db: DbSession) -> Response:
    """Deletes a staged or undone import and its stored file. An undone IBKR import's rows stay
    held in later sync imports (`sync_holds`), as while it was undone."""
    repo = ImportBatchesRepository(db, user.household_id)
    batch = await _get_batch(repo, batch_id, lock=True)
    _require_editable(batch)
    if _source(batch) is imp.ImportSource.IBKR and batch.status is ImportStatus.UNDONE:
        rows = await repo.rows(batch.id)
        kept = (ImportRowStatus.NEW, ImportRowStatus.HELD)
        keys = (ibkr.row_key(r.data) for r in rows if r.status in kept)
        await SyncHoldsRepository(db, user.household_id).add(batch.account_id, filter(None, keys))
    await repo.delete(batch)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{batch_id}/raw", responses={404: {}})
async def download_raw(batch_id: uuid.UUID, user: CurrentUserDep, db: DbSession) -> Response:
    """The batch's first uploaded file (`/files/{file_id}/raw` gives any of them)."""
    repo = ImportBatchesRepository(db, user.household_id)
    batch = await _get_batch(repo, batch_id)
    files = await repo.files(batch.id)
    if not files:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
    first = await repo.file(batch.id, files[0].id)
    assert first is not None
    return _file_response(first)


@router.get("/{batch_id}/files/{file_id}/raw", responses={404: {}})
async def download_file(
    batch_id: uuid.UUID, file_id: uuid.UUID, user: CurrentUserDep, db: DbSession
) -> Response:
    """One of the batch's original uploaded files."""
    repo = ImportBatchesRepository(db, user.household_id)
    batch = await _get_batch(repo, batch_id)
    f = await repo.file(batch.id, file_id)
    if f is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
    return _file_response(f)


def _file_response(f: ImportFile) -> Response:
    safe = "".join(c for c in f.filename if c.isalnum() or c in "._- ") or "import.csv"
    xml = safe.lower().endswith(".xml")
    return Response(
        content=f.raw,
        media_type="application/xml" if xml else "text/csv",
        headers={"Content-Disposition": f'attachment; filename="{safe}"'},
    )
