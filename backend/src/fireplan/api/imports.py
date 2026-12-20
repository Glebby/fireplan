"""Imports: upload -> staged rows -> preview (duplicates, unmapped instruments, errors) ->
commit -> optional one-click undo. The original file is kept for re-parsing (decision 51)."""

from __future__ import annotations

import json
import uuid
from collections import Counter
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
    PriceSource,
    SymbolSource,
    Transaction,
    TransactionType,
)
from fireplan.portfolio import catalogue
from fireplan.portfolio import importing as imp
from fireplan.repositories.portfolio import (
    AccountsRepository,
    ImportBatchesRepository,
    InstrumentsRepository,
    TransactionsRepository,
)
from fireplan.schemas import (
    ImportBatchOut,
    ImportCommitIn,
    ImportCommitOut,
    ImportOptions,
    ImportPreviewOut,
    ImportRowOut,
    InstrumentMappingIn,
    UnmappedInstrumentOut,
)

router = APIRouter(prefix="/imports", tags=["imports"])

_422 = status.HTTP_422_UNPROCESSABLE_CONTENT
_EDITABLE = (ImportStatus.STAGED, ImportStatus.UNDONE)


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


async def _stage(
    db: DbSession, batch: ImportBatch, account: Account, options: ImportOptions
) -> None:
    """(Re-)parse the raw file into staged rows using `options`, then resolve them."""
    try:
        headers, table = imp.read_table(batch.raw)
    except imp.ImportFileError as exc:
        raise HTTPException(_422, str(exc)) from exc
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
    batch.options = {
        "headers": headers,
        "mapping": {k.value: v for k, v in mapping.items()},
        "date_format": options.date_format,
    }
    await ImportBatchesRepository(db, batch.household_id).clear_rows(batch.id)
    for p in parsed:
        data = dict(p.data)
        if p.error:
            data["parse_error"] = p.error
        db.add(
            ImportRow(
                household_id=batch.household_id,
                batch_id=batch.id,
                row_number=p.row_number,
                data=data,
                status=ImportRowStatus.ERROR if p.error else ImportRowStatus.NEW,
                message=p.error,
            )
        )
    await db.flush()
    await _resolve(db, batch)


async def _resolve(db: DbSession, batch: ImportBatch) -> list[ImportRow]:
    household_id = batch.household_id
    repo = ImportBatchesRepository(db, household_id)
    rows = list(await repo.rows(batch.id))
    instruments = await InstrumentsRepository(db, household_id).list()
    csv_symbols = dict(
        (
            await db.execute(
                select(InstrumentSymbol.symbol, InstrumentSymbol.instrument_id).where(
                    InstrumentSymbol.household_id == household_id,
                    InstrumentSymbol.source == SymbolSource.CSV,
                )
            )
        ).all()
    )
    txs = TransactionsRepository(db, household_id)
    resolutions = imp.resolve(
        [(r.data, r.data.get("parse_error")) for r in rows],
        account_id=batch.account_id,
        index=imp.InstrumentIndex.build(instruments, csv_symbols),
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
        source=batch.source,
        filename=batch.filename,
        status=batch.status,
        created_at=batch.created_at,
        committed_at=batch.committed_at,
        undone_at=batch.undone_at,
        counts={s: counts.get(s, 0) for s in ImportRowStatus},
        transactions=int(count or 0),
    )


async def _preview(db: DbSession, batch: ImportBatch) -> ImportPreviewOut:
    rows = list(await ImportBatchesRepository(db, batch.household_id).rows(batch.id))
    options = batch.options or {}
    mapping = {imp.ImportField(k): v for k, v in (options.get("mapping") or {}).items()}
    unmapped: dict[str, UnmappedInstrumentOut] = {}
    for r in rows:
        if r.status is ImportRowStatus.UNMAPPED:
            key = imp.instrument_key(r.data) or ""
            entry = unmapped.get(key)
            if entry is None:
                unmapped[key] = UnmappedInstrumentOut(
                    key=key,
                    isin=r.data.get("isin"),
                    symbol=r.data.get("symbol"),
                    name=r.data.get("name"),
                    currency=r.data.get("currency"),
                    rows=1,
                )
            else:
                entry.rows += 1
    return ImportPreviewOut(
        batch=await _batch_out(db, batch, rows),
        headers=options.get("headers") or [],
        mapping=mapping,
        date_format=options.get("date_format"),
        missing_fields=[f for f in imp.REQUIRED_FIELDS if f not in mapping],
        rows=[
            ImportRowOut(
                row_number=r.row_number,
                status=r.status,
                message=r.message,
                instrument_id=r.instrument_id,
                data={k: v for k, v in r.data.items() if k != "parse_error"},
            )
            for r in rows
        ],
        unmapped=sorted(unmapped.values(), key=lambda u: u.key),
    )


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
    """Stages a CSV file for `account_id` and returns the preview. Nothing is committed yet."""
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
    """Re-parses the original file with a different column mapping or date format."""
    batch = await _get_batch(ImportBatchesRepository(db, user.household_id), batch_id)
    _require_editable(batch)
    account = await _account(db, user, batch.account_id)
    await _stage(db, batch, account, body)
    await db.commit()
    return await _preview(db, batch)


@router.post("/{batch_id}/mappings", responses={404: {}, 409: {}, 422: {}})
async def map_instrument(
    batch_id: uuid.UUID, body: InstrumentMappingIn, user: CurrentUserDep, db: DbSession
) -> ImportPreviewOut:
    """Remembers that `key` (a symbol or ISIN in import files) means `instrument_id`."""
    batch = await _get_batch(ImportBatchesRepository(db, user.household_id), batch_id)
    _require_editable(batch)
    if await InstrumentsRepository(db, user.household_id).get(body.instrument_id) is None:
        raise HTTPException(_422, "Unknown instrument")
    existing = await db.scalar(
        select(InstrumentSymbol).where(
            InstrumentSymbol.household_id == user.household_id,
            InstrumentSymbol.source == SymbolSource.CSV,
            InstrumentSymbol.symbol == body.key,
        )
    )
    if existing is None:
        db.add(
            InstrumentSymbol(
                household_id=user.household_id,
                instrument_id=body.instrument_id,
                source=SymbolSource.CSV,
                symbol=body.key,
            )
        )
    else:
        existing.instrument_id = body.instrument_id
    await db.flush()
    await _resolve(db, batch)
    await db.commit()
    return await _preview(db, batch)


@router.post("/{batch_id}/instruments", responses={404: {}, 409: {}})
async def create_unmapped_instruments(
    batch_id: uuid.UUID, user: CurrentUserDep, db: DbSession
) -> ImportPreviewOut:
    """Creates an instrument for every unmapped ISIN (catalogue defaults where known)."""
    batch = await _get_batch(ImportBatchesRepository(db, user.household_id), batch_id)
    _require_editable(batch)
    preview = await _preview(db, batch)
    repo = InstrumentsRepository(db, user.household_id)
    for item in preview.unmapped:
        if not item.isin:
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
            instrument = Instrument(
                name=entry.name,
                isin=entry.isin,
                kind=entry.kind,
                currency=entry.currency,
                price_source=PriceSource.YAHOO if entry.yahoo_symbol else PriceSource.MANUAL,
                symbols=[
                    InstrumentSymbol(
                        household_id=user.household_id,
                        source=SymbolSource.YAHOO,
                        symbol=entry.yahoo_symbol,
                    )
                ]
                if entry.yahoo_symbol
                else [],
                allocation=[
                    InstrumentAllocation(asset_class=c, weight=w)
                    for c, w in entry.allocation.items()
                ],
            )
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
    """Adds the batch's new rows to the ledger. Duplicates are always skipped."""
    batch = await _get_batch(ImportBatchesRepository(db, user.household_id), batch_id)
    _require_editable(batch)
    rows = await _resolve(db, batch)
    blocking = [r for r in rows if r.status in (ImportRowStatus.ERROR, ImportRowStatus.UNMAPPED)]
    if blocking and not body.skip_invalid:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{len(blocking)} rows have errors or unmapped instruments; fix them or skip them",
        )
    new_rows = [r for r in rows if r.status is ImportRowStatus.NEW]
    repo = TransactionsRepository(db, user.household_id)
    try:
        for r in new_rows:
            d: dict[str, Any] = r.data
            assert r.dedupe_hash is not None
            await repo.add(
                Transaction(
                    account_id=batch.account_id,
                    type=TransactionType(d["type"]),
                    trade_date=imp.parse_date(d["trade_date"], "%Y-%m-%d"),
                    instrument_id=r.instrument_id,
                    quantity=Decimal(d["quantity"]) if d.get("quantity") else None,
                    price=Decimal(d["price"]) if d.get("price") else None,
                    amount=Decimal(d["amount"]),
                    currency=d["currency"],
                    description=d.get("description") or d.get("name"),
                    external_id=d.get("external_id"),
                    dedupe_hash=r.dedupe_hash,
                    import_batch_id=batch.id,
                )
            )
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
    return ImportCommitOut(batch=await _batch_out(db, batch, list(rows)), created=len(new_rows))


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
