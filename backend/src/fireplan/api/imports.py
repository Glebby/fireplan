"""Imports: upload -> staged rows -> preview (duplicates, unmapped instruments, errors) ->
commit -> optional one-click undo. The original file is kept for re-parsing (decision 51).

The file format is detected from the header: a known broker export (AJ Bell, ...) or the generic
CSV importer with a column mapping (ADR 0008)."""

from __future__ import annotations

import json
import re
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile, status
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from fireplan.api.accounts import get_account_or_404
from fireplan.auth.deps import CurrentUser, CurrentUserDep
from fireplan.auth.service import utcnow
from fireplan.db import DbSession
from fireplan.jobs.triggers import RevaluateDep
from fireplan.models import (
    Account,
    AccountKind,
    AssetClass,
    ImportBatch,
    ImportRow,
    ImportRowStatus,
    ImportStatus,
    Instrument,
    InstrumentAllocation,
    InstrumentKind,
    InstrumentSymbol,
    Price,
    PriceSource,
    SymbolSource,
    Transaction,
    TransactionType,
)
from fireplan.portfolio import brokers, catalogue, matching, price_check, snapshot
from fireplan.portfolio import importing as imp
from fireplan.portfolio.holdings import TxRow, Valuer, replay, value_state
from fireplan.portfolio.service import HouseholdLedger, load_ledger
from fireplan.repositories.portfolio import (
    AccountsRepository,
    ImportBatchesRepository,
    InstrumentsRepository,
    PricesRepository,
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

router = APIRouter(prefix="/imports", tags=["imports"])

_422 = status.HTTP_422_UNPROCESSABLE_CONTENT
_EDITABLE = (ImportStatus.STAGED, ImportStatus.UNDONE)
_HIDDEN_KEYS = ("parse_error", "ignored")


async def _get_batch(repo: ImportBatchesRepository, batch_id: uuid.UUID) -> ImportBatch:
    batch = await repo.get(batch_id)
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


async def _stage(
    db: DbSession, batch: ImportBatch, account: Account, options: ImportOptions
) -> None:
    """(Re-)parse the raw file into staged rows using `options`, then resolve them."""
    try:
        headers, table = imp.read_table(batch.raw)
    except imp.ImportFileError as exc:
        raise HTTPException(_422, str(exc)) from exc
    source = options.source or brokers.detect(headers)
    fmt = brokers.FORMATS.get(source)
    if fmt is None:
        mapping = options.mapping or imp.detect_mapping(headers)
        unknown = [h for h in mapping.values() if h not in headers]
        if unknown:
            raise HTTPException(_422, f"No column named {unknown[0]!r}")
        parsed = imp.parse_rows(
            headers,
            table,
            mapping,
            date_format=options.date_format,
            default_currency=account.currency,
        )
    else:
        if not fmt.matches(headers):
            raise HTTPException(_422, f"This file isn't in the {source.value} format")
        mapping, parsed = {}, fmt.parse(headers, table)
    batch.source = source.value
    batch.options = {
        "headers": headers,
        "mapping": {k.value: v for k, v in mapping.items()},
        "date_format": options.date_format if fmt is None else None,
    }
    await ImportBatchesRepository(db, batch.household_id).clear_rows(batch.id)
    for p in parsed:
        data = dict(p.data)
        if p.error:
            data["parse_error"] = p.error
        if p.ignored:
            data["ignored"] = p.ignored
        db.add(
            ImportRow(
                household_id=batch.household_id,
                batch_id=batch.id,
                row_number=p.row_number,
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
    await _resolve(db, batch)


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


async def _resolve(db: DbSession, batch: ImportBatch) -> list[ImportRow]:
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
        )
    for row, res in zip(rows, resolutions, strict=True):
        row.status = res.status
        row.message = res.message
        row.instrument_id = res.instrument_id
        row.dedupe_hash = res.dedupe_hash
    await db.flush()
    return rows


async def _batch_out(db: DbSession, batch: ImportBatch, rows: list[ImportRow]) -> ImportBatchOut:
    count = await db.scalar(
        select(func.count())
        .select_from(Transaction)
        .where(
            Transaction.household_id == batch.household_id,
            Transaction.import_batch_id == batch.id,
        )
    )
    counts = Counter(r.status for r in rows)
    return ImportBatchOut(
        id=batch.id,
        account_id=batch.account_id,
        source=_source(batch),
        filename=batch.filename,
        status=batch.status,
        created_at=batch.created_at,
        committed_at=batch.committed_at,
        undone_at=batch.undone_at,
        counts={s: counts.get(s, 0) for s in ImportRowStatus},
        transactions=int(count or 0),
    )


def _suggestions(
    name: str | None, candidates: list[matching.Candidate]
) -> list[InstrumentSuggestionOut]:
    if not name:
        return []
    return [
        InstrumentSuggestionOut(
            instrument_id=s.candidate.instrument_id,
            catalogue_ticker=s.candidate.catalogue_ticker,
            name=s.candidate.name,
            currency=s.candidate.currency,
            isin=s.candidate.isin,
            score=s.score,
        )
        for s in matching.suggest(name, candidates)
    ]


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
) -> list[tuple[ImportRow, imp.PlannedTx]]:
    """What committing adds to the ledger, for each new row (used by the preview and commit)."""
    out: list[tuple[ImportRow, imp.PlannedTx]] = []
    transactions = ledger.transactions[batch.account_id]
    for r in rows:
        if r.status is not ImportRowStatus.NEW:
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
    for iid in ids:
        pos_after = after.positions.get(iid)
        q_before = before.positions[iid].quantity if iid in before.positions else Decimal(0)
        q_after = pos_after.quantity if pos_after else Decimal(0)
        value: Decimal | None = Decimal(0)
        if q_after:
            value = valuer_after.units_value(iid, q_after, today)[0]
            if value is None and pos_after:
                value = pos_after.cost_base  # book cost, as in the total
        positions.append(
            ImportPositionOut(
                instrument_id=iid,
                quantity_before=q_before,
                quantity_after=q_after,
                value_after_base=value,
            )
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
    db: DbSession, batch: ImportBatch, unmapped: dict[str, UnmappedInstrumentOut]
) -> None:
    if any(u.isin is None for u in unmapped.values()):
        instruments = await InstrumentsRepository(db, batch.household_id).list()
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
    for u in unmapped.values():
        # The one-click "create instruments" covers identifiers and names nothing resembles;
        # a name with suggestions might be one of them, so it's created only on request.
        u.create_default = bool(
            u.isin or imp.yahoo_symbol(u.ticker, u.exchange) or not u.suggestions
        )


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


async def _preview(db: DbSession, batch: ImportBatch) -> ImportPreviewOut:
    rows = list(await ImportBatchesRepository(db, batch.household_id).rows(batch.id))
    options = batch.options or {}
    mapping = {imp.ImportField(k): v for k, v in (options.get("mapping") or {}).items()}
    unmapped = _unmapped(rows)
    await _with_suggestions(db, batch, unmapped)
    instruments = {i.id: i for i in await InstrumentsRepository(db, batch.household_id).list()}
    ledger = await _ledger_for(db, batch, rows) if batch.status in _EDITABLE else None
    mapped, price_warnings = _mapped(
        rows, await _mappings(db, batch), instruments, ledger, batch.account_id
    )
    effect = None
    if ledger is not None:
        notes = [*await _snapshot_notes(db, batch), *price_warnings]
        effect = _effect(batch, rows, _planned(batch, rows, instruments, ledger), ledger, notes)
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


def _catalogue_instrument(entry: catalogue.CatalogueEntry, household_id: uuid.UUID) -> Instrument:
    return Instrument(
        name=entry.name,
        isin=entry.isin,
        kind=entry.kind,
        currency=entry.currency,
        price_source=PriceSource.YAHOO if entry.yahoo_symbol else PriceSource.MANUAL,
        symbols=[
            InstrumentSymbol(
                household_id=household_id, source=SymbolSource.YAHOO, symbol=entry.yahoo_symbol
            )
        ]
        if entry.yahoo_symbol
        else [],
        allocation=[
            InstrumentAllocation(asset_class=c, weight=w) for c, w in entry.allocation.items()
        ],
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
    out = []
    for batch in await repo.list_for_account(account_id):
        out.append(await _batch_out(db, batch, list(await repo.rows(batch.id))))
    return out


@router.post("", status_code=status.HTTP_201_CREATED, responses={404: {}, 422: {}})
async def upload_import(
    user: CurrentUserDep,
    db: DbSession,
    account_id: Annotated[uuid.UUID, Form()],
    file: Annotated[UploadFile, File(description="CSV file (UTF-8 or Windows-1252, max 5 MB)")],
    options: Annotated[str | None, Form(description="ImportOptions as JSON")] = None,
) -> ImportPreviewOut:
    """Stages a CSV file for `account_id` and returns the preview. Nothing is committed yet.
    The format (a broker export or generic CSV) is detected unless `options.source` is given."""
    account = await _account(db, user, account_id)
    try:
        opts = ImportOptions.model_validate(json.loads(options)) if options else ImportOptions()
    except (ValueError, ValidationError) as exc:
        raise HTTPException(_422, "Invalid import options") from exc
    raw = await file.read(imp.MAX_BYTES + 1)
    if len(raw) > imp.MAX_BYTES:
        raise HTTPException(_422, "The file is larger than 5 MB")

    batch = await ImportBatchesRepository(db, user.household_id).add(
        ImportBatch(
            account_id=account.id,
            source=imp.SOURCE_GENERIC_CSV,
            filename=(file.filename or "upload.csv")[:255],
            raw=raw,
            status=ImportStatus.STAGED,
            created_by_id=user.id,
        )
    )
    await _stage(db, batch, account, opts)
    await db.commit()
    return await _preview(db, batch)


@router.get("/{batch_id}", responses={404: {}})
async def get_import(batch_id: uuid.UUID, user: CurrentUserDep, db: DbSession) -> ImportPreviewOut:
    """The preview, re-resolved against the current ledger and instrument mappings."""
    batch = await _get_batch(ImportBatchesRepository(db, user.household_id), batch_id)
    if batch.status in _EDITABLE:
        await _resolve(db, batch)
        await db.commit()
    return await _preview(db, batch)


@router.put("/{batch_id}/options", responses={404: {}, 409: {}, 422: {}})
async def set_import_options(
    batch_id: uuid.UUID, body: ImportOptions, user: CurrentUserDep, db: DbSession
) -> ImportPreviewOut:
    """Re-parses the original file with another format, column mapping or date format.
    Without `source`, the batch keeps its current format."""
    batch = await _get_batch(ImportBatchesRepository(db, user.household_id), batch_id)
    _require_editable(batch)
    account = await _account(db, user, batch.account_id)
    if body.source is None:
        body = body.model_copy(update={"source": _source(batch)})
    await _stage(db, batch, account, body)
    await db.commit()
    return await _preview(db, batch)


@router.post("/{batch_id}/mappings", responses={404: {}, 409: {}, 422: {}})
async def map_instrument(
    batch_id: uuid.UUID, body: InstrumentMappingIn, user: CurrentUserDep, db: DbSession
) -> ImportPreviewOut:
    """Remembers that `key` (a symbol, ISIN or name in this kind of import file) means an
    instrument. A catalogue line is added to the household's instruments first if needed."""
    batch = await _get_batch(ImportBatchesRepository(db, user.household_id), batch_id)
    _require_editable(batch)
    repo = InstrumentsRepository(db, user.household_id)
    if body.catalogue_ticker is not None:
        entry = catalogue.find(ticker=body.catalogue_ticker)
        if entry is None:
            raise HTTPException(_422, "Unknown catalogue ticker")
        held = await repo.get_by_isin(entry.isin, entry.currency)
        instrument = held[0] if held else None
        if instrument is None:
            instrument = await repo.add(_catalogue_instrument(entry, user.household_id))
        instrument_id = instrument.id
    else:
        assert body.instrument_id is not None
        if await repo.get(body.instrument_id) is None:
            raise HTTPException(_422, "Unknown instrument")
        instrument_id = body.instrument_id
    await _remember(db, batch, body.key, instrument_id)
    try:
        await db.flush()
        await _resolve(db, batch)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Couldn't save the mapping") from exc
    return await _preview(db, batch)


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


def _guess_kind(name: str) -> InstrumentKind:
    return (
        InstrumentKind.ETF if re.search(r"\bETF\b", name, re.IGNORECASE) else InstrumentKind.OTHER
    )


async def _instrument_for_name(
    db: DbSession, batch: ImportBatch, item: UnmappedInstrumentOut
) -> Instrument:
    """A new (or the household's matching catalogue) instrument for a key without an ISIN:
    from the catalogue or a Yahoo symbol when the file gives an exchange ticker, else a manually
    priced one named after the file."""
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
        return await repo.add(_catalogue_instrument(entry, household_id))
    name = (item.name or item.symbol or item.key)[:200]
    return await repo.add(
        Instrument(
            name=name,
            kind=_guess_kind(name),
            currency=item.currency or "GBP",
            price_source=PriceSource.YAHOO if yahoo else PriceSource.MANUAL,
            symbols=[
                InstrumentSymbol(household_id=household_id, source=SymbolSource.YAHOO, symbol=yahoo)
            ]
            if yahoo
            else [],
            allocation=[InstrumentAllocation(asset_class=AssetClass.OTHER, weight=Decimal(1))],
        )
    )


@router.post("/{batch_id}/instruments", responses={404: {}, 409: {}})
async def create_unmapped_instruments(
    batch_id: uuid.UUID,
    user: CurrentUserDep,
    db: DbSession,
    body: CreateInstrumentsIn | None = None,
) -> ImportPreviewOut:
    """Creates instruments for unmapped keys (`body.keys`, else those with `create_default`):
    from the catalogue where the ISIN or ticker is known, with a Yahoo symbol for other exchange
    tickers, else manually priced and named after the file. Keys without an ISIN are remembered
    as mappings to the new instruments."""
    batch = await _get_batch(ImportBatchesRepository(db, user.household_id), batch_id)
    _require_editable(batch)
    rows = list(await ImportBatchesRepository(db, user.household_id).rows(batch.id))
    wanted = set(body.keys) if body and body.keys is not None else None
    unmapped = _unmapped(rows, wanted)
    await _with_suggestions(db, batch, unmapped)
    repo = InstrumentsRepository(db, user.household_id)
    for item in unmapped.values():
        if wanted is None and not item.create_default:
            continue
        if not item.isin:
            instrument = await _instrument_for_name(db, batch, item)
            await _remember(db, batch, item.key, instrument.id)
            continue
        entry = catalogue.find(isin=item.isin)
        if entry and item.currency and item.currency in ("GBP", "GBX", "USD", "EUR"):
            # Prefer the catalogue line quoted in the row's currency, if there is one.
            same = [
                e
                for e in catalogue.CATALOGUE
                if e.isin == item.isin and e.currency == item.currency
            ]
            entry = same[0] if same else entry
        if entry:
            instrument = _catalogue_instrument(entry, user.household_id)
        else:
            instrument = Instrument(
                name=(item.name or item.isin)[:200],
                isin=item.isin,
                kind=InstrumentKind.OTHER,
                currency=item.currency or "GBP",
                price_source=PriceSource.MANUAL,
                allocation=[InstrumentAllocation(asset_class=AssetClass.OTHER, weight=Decimal(1))],
            )
        if await repo.get_by_isin(instrument.isin or "", instrument.currency):
            continue
        await repo.add(instrument)
    try:
        await db.flush()
        await _resolve(db, batch)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Couldn't create the instruments") from exc
    return await _preview(db, batch)


@router.post("/{batch_id}/commit", responses={404: {}, 409: {}})
async def commit_import(
    batch_id: uuid.UUID,
    body: ImportCommitIn,
    user: CurrentUserDep,
    db: DbSession,
    revalue: RevaluateDep,
) -> ImportCommitOut:
    """Adds the batch's new rows to the ledger. Duplicates and ignored rows are always
    skipped."""
    batch = await _get_batch(ImportBatchesRepository(db, user.household_id), batch_id)
    _require_editable(batch)
    rows = await _resolve(db, batch)
    blocking = [r for r in rows if r.status in (ImportRowStatus.ERROR, ImportRowStatus.UNMAPPED)]
    if blocking and not body.skip_invalid:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{len(blocking)} rows have errors or unmapped instruments; fix them or skip them",
        )
    instruments = {i.id: i for i in await InstrumentsRepository(db, user.household_id).list()}
    ledger = await load_ledger(db, user.household_id, account_ids=[batch.account_id])
    planned = _planned(batch, rows, instruments, ledger)
    repo = TransactionsRepository(db, user.household_id)
    prices = 0
    try:
        for _, p in planned:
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
                    import_batch_id=batch.id,
                )
            )
        if _is_snapshot(batch):
            prices = await _apply_snapshot_extras(db, batch, rows, instruments)
        batch.status = ImportStatus.COMMITTED
        batch.committed_at = utcnow()
        batch.undone_at = None
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The ledger changed while committing; try again"
        ) from exc
    await revalue(user.household_id)
    return ImportCommitOut(
        batch=await _batch_out(db, batch, list(rows)), created=len(planned), prices_recorded=prices
    )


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
    batch = await _get_batch(repo, batch_id)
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
    """Deletes a staged or undone import and its stored file."""
    repo = ImportBatchesRepository(db, user.household_id)
    batch = await _get_batch(repo, batch_id)
    _require_editable(batch)
    await repo.delete(batch)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{batch_id}/raw", responses={404: {}})
async def download_raw(batch_id: uuid.UUID, user: CurrentUserDep, db: DbSession) -> Response:
    """The original uploaded file."""
    batch = await _get_batch(ImportBatchesRepository(db, user.household_id), batch_id)
    safe = "".join(c for c in batch.filename if c.isalnum() or c in "._- ") or "import.csv"
    return Response(
        content=batch.raw,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{safe}"'},
    )
