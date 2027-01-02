"""Reads a household export file into an empty household (issue #43, ADR 0012).

`parse` checks the whole file before anything is written: the JSON, the format and version, every
field, and every reference between objects. `import_household` then gives every object a new ID,
also inside the JSON blobs (scenario params and pinned pots, import options and rows), recomputes
the ID-based dedupe hashes, and inserts it all in the caller's transaction.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from fireplan.models import (
    Account,
    AccountValuation,
    ImportBatch,
    ImportFile,
    ImportRow,
    Instrument,
    InstrumentSymbol,
    Person,
    Price,
    Provider,
    ProviderIntegration,
    Scenario,
    SyncHold,
    Tag,
    Transaction,
)
from fireplan.portfolio import ledger
from fireplan.repositories.transfer import HouseholdDataRepository
from fireplan.schemas.planner import PotOut, ScenarioParams
from fireplan.transfer.format import FORMAT, FORMAT_VERSION, HouseholdExportV1

_MAX_ERRORS = 5


class InvalidFile(Exception):
    """The file can't be imported; the message says why (no amounts in it)."""


class NotEmpty(Exception):
    pass


@dataclass(frozen=True)
class ImportSummary:
    people: int
    accounts: int
    instruments: int
    transactions: int
    import_batches: int
    scenarios: int
    # Providers with an integration whose credentials must be entered again.
    needs_credentials: list[str]


def _where(loc: Iterable[int | str]) -> str:
    return ".".join(str(part) for part in loc) or "(file)"


def parse(raw: bytes) -> HouseholdExportV1:
    try:
        doc = json.loads(raw)
    except (UnicodeDecodeError, ValueError) as exc:
        raise InvalidFile("The file isn't valid JSON.") from exc
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise InvalidFile("This isn't a fireplan household export.")
    version = doc.get("format_version")
    if version != FORMAT_VERSION:
        raise InvalidFile(
            f"Unsupported format version {version!r}: this server reads version {FORMAT_VERSION}."
        )
    try:
        data = HouseholdExportV1.model_validate(doc)
    except ValidationError as exc:
        # Locations and messages only: the values may be amounts.
        problems = [f"{_where(e['loc'])}: {e['msg']}" for e in exc.errors()[:_MAX_ERRORS]]
        more = exc.error_count() - len(problems)
        raise InvalidFile(
            "The file has invalid data: "
            + "; ".join(problems)
            + (f" (+{more} more)" if more else "")
        ) from exc
    _check(data)
    return data


def _unique(what: str, ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    counts = Counter(ids)
    if dupes := [i for i, n in counts.items() if n > 1]:
        raise InvalidFile(f"Two {what} have the same id ({dupes[0]}).")
    return set(counts)


def _check(data: HouseholdExportV1) -> None:
    people = _unique("people", (p.id for p in data.people))
    tags = _unique("tags", (t.id for t in data.tags))
    providers = _unique("providers", (p.id for p in data.providers))
    accounts = _unique("accounts", (a.id for a in data.accounts))
    instruments = _unique("instruments", (i.id for i in data.instruments))
    batches = _unique("import batches", (b.id for b in data.import_batches))
    _unique("transactions", (t.id for t in data.transactions))
    _unique("import files", (f.id for b in data.import_batches for f in b.files))
    _unique("import rows", (r.id for b in data.import_batches for r in b.rows))
    _unique("scenarios", (s.id for s in data.scenarios))

    def ref(value: uuid.UUID | None, known: set[uuid.UUID], what: str, where: str) -> None:
        if value is not None and value not in known:
            raise InvalidFile(f"{where} refers to a {what} that isn't in the file ({value}).")

    if sum(p.is_primary for p in data.people) > 1:
        raise InvalidFile("More than one person is marked as primary.")
    if sum(s.is_default for s in data.scenarios) > 1:
        raise InvalidFile("More than one scenario is marked as the default.")
    for a in data.accounts:
        where = f"Account {a.name!r}"
        ref(a.provider_id, providers, "provider", where)
        ref(a.owner_person_id, people, "person", where)
        for tag_id in a.tag_ids:
            ref(tag_id, tags, "tag", where)
    for t in data.transactions:
        where = f"A transaction on {t.trade_date}"
        ref(t.account_id, accounts, "account", where)
        ref(t.instrument_id, instruments, "instrument", where)
        ref(t.import_batch_id, batches, "import batch", where)
    for b in data.import_batches:
        where = f"Import {b.filename!r}"
        ref(b.account_id, accounts, "account", where)
        files = {f.id for f in b.files}
        for r in b.rows:
            ref(r.file_id, files, "file of the same import", f"{where}, row {r.row_number}")
            ref(r.instrument_id, instruments, "instrument", f"{where}, row {r.row_number}")
        for f in b.files:
            try:
                base64.b64decode(f.content_base64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise InvalidFile(f"{where}: file {f.filename!r} isn't valid base64.") from exc
    for s in data.scenarios:
        try:
            ScenarioParams.model_validate(s.params)
            for pot in s.snapshot or []:
                PotOut.model_validate(pot)
        except ValidationError as exc:
            raise InvalidFile(f"Scenario {s.name!r} has invalid planner settings.") from exc


class _Ids:
    """Old id -> new id, for every object in the file."""

    def __init__(self) -> None:
        self.map: dict[uuid.UUID, uuid.UUID] = {}
        self.text: dict[str, str] = {}

    def add(self, old: uuid.UUID) -> None:
        new = uuid.uuid4()
        self.map[old] = new
        self.text[str(old)] = str(new)

    def __call__(self, old: uuid.UUID | None) -> uuid.UUID | None:
        return None if old is None else self.map[old]

    def one(self, old: uuid.UUID) -> uuid.UUID:
        return self.map[old]

    def json(self, value: Any) -> Any:
        """A copy of a JSON value with every known id (as a string or a key) replaced."""
        if isinstance(value, str):
            return self.text.get(value, value)
        if isinstance(value, list):
            return [self.json(v) for v in value]
        if isinstance(value, dict):
            return {self.text.get(k, k): self.json(v) for k, v in value.items()}
        return value


async def import_household(
    db: AsyncSession, household_id: uuid.UUID, data: HouseholdExportV1
) -> ImportSummary:
    """Fills the (empty) household from `data`. Raises NotEmpty if it has data already. The
    caller commits, or rolls back on an error."""
    repo = HouseholdDataRepository(db, household_id)
    household = await repo.lock()
    if not await repo.is_empty():
        raise NotEmpty

    ids = _Ids()
    for p in data.people:
        ids.add(p.id)
    for t in data.tags:
        ids.add(t.id)
    for pr in data.providers:
        ids.add(pr.id)
    for a in data.accounts:
        ids.add(a.id)
    for i in data.instruments:
        ids.add(i.id)
    for b in data.import_batches:
        ids.add(b.id)
        for f in b.files:
            ids.add(f.id)
        for r in b.rows:
            ids.add(r.id)
    for s in data.scenarios:
        ids.add(s.id)
    for tx in data.transactions:
        ids.add(tx.id)
    # Link ids pair transactions (no table of their own); one new id per old one, and the same
    # one if a link id happens to be an object's id.
    links: dict[uuid.UUID, uuid.UUID] = {}
    for tx in data.transactions:
        if tx.link_id is not None and tx.link_id not in links:
            links[tx.link_id] = ids.map.get(tx.link_id) or uuid.uuid4()
    for old, new in links.items():
        ids.text.setdefault(str(old), str(new))

    h = data.household
    household.name = h.name
    household.base_currency = h.base_currency
    household.jurisdiction = h.jurisdiction
    household.instrument_lookup_enabled = h.instrument_lookup_enabled

    await repo.insert(
        Person,
        [
            {
                "id": ids.one(p.id),
                "name": p.name,
                "date_of_birth": p.date_of_birth,
                "tax_region": p.tax_region,
                "is_primary": p.is_primary,
                "created_at": p.created_at,
            }
            for p in data.people
        ],
    )
    await repo.insert(Tag, [{"id": ids.one(t.id), "name": t.name} for t in data.tags])
    await repo.insert(
        Provider,
        [
            {
                "id": ids.one(p.id),
                "name": p.name,
                "integration": p.integration,
                "created_at": p.created_at,
            }
            for p in data.providers
        ],
    )
    await repo.insert(
        Account,
        [
            {
                "id": ids.one(a.id),
                "name": a.name,
                "wrapper": a.wrapper,
                "kind": a.kind,
                "provider_id": ids(a.provider_id),
                "broker_account_id": a.broker_account_id,
                "currency": a.currency,
                "owner_person_id": ids(a.owner_person_id),
                "include_in_planner": a.include_in_planner,
                "created_at": a.created_at,
            }
            for a in data.accounts
        ],
    )
    await repo.insert_account_tags(
        [
            {"account_id": ids.one(a.id), "tag_id": ids.one(t)}
            for a in data.accounts
            for t in a.tag_ids
        ]
    )
    await repo.insert(
        AccountValuation,
        [
            {
                "account_id": ids.one(a.id),
                "valuation_date": v.valuation_date,
                "value": v.value,
                "note": v.note,
                "created_at": v.created_at,
            }
            for a in data.accounts
            for v in a.valuations
        ],
    )
    await repo.insert(
        SyncHold,
        [{"account_id": ids.one(a.id), "key_hash": k} for a in data.accounts for k in a.sync_holds],
    )
    await repo.insert(
        Instrument,
        [
            {
                "id": ids.one(i.id),
                "name": i.name,
                "isin": i.isin,
                "kind": i.kind,
                "currency": i.currency,
                "price_source": i.price_source,
                "coupon_rate": i.coupon_rate,
                "maturity_date": i.maturity_date,
                "allocation_guessed": i.allocation_guessed,
                "created_at": i.created_at,
            }
            for i in data.instruments
        ],
    )
    await repo.insert(
        InstrumentSymbol,
        [
            {"instrument_id": ids.one(i.id), "source": s.source, "symbol": s.symbol}
            for i in data.instruments
            for s in i.symbols
        ],
    )
    await repo.insert_allocations(
        [
            {"instrument_id": ids.one(i.id), "asset_class": x.asset_class, "weight": x.weight}
            for i in data.instruments
            for x in i.allocation
        ]
    )
    await repo.insert(
        Price,
        [
            {
                "instrument_id": ids.one(i.id),
                "price_date": p.price_date,
                "close": p.close,
                "source": p.source,
            }
            for i in data.instruments
            for p in i.prices
        ],
    )
    await repo.insert(
        ImportBatch,
        [
            {
                "id": ids.one(b.id),
                "account_id": ids.one(b.account_id),
                "source": b.source,
                "filename": b.filename,
                "options": ids.json(b.options),
                "status": b.status,
                "origin": b.origin,
                "created_by_id": None,
                "created_at": b.created_at,
                "committed_at": b.committed_at,
                "undone_at": b.undone_at,
            }
            for b in data.import_batches
        ],
    )
    await repo.insert(
        ImportFile,
        [
            {
                "id": ids.one(f.id),
                "batch_id": ids.one(b.id),
                "position": f.position,
                "filename": f.filename,
                "raw": base64.b64decode(f.content_base64, validate=True),
            }
            for b in data.import_batches
            for f in b.files
        ],
    )
    await repo.insert(
        ImportRow,
        [
            {
                "id": ids.one(r.id),
                "batch_id": ids.one(b.id),
                "file_id": ids.one(r.file_id),
                "row_number": r.row_number,
                "file_row": r.file_row,
                "data": ids.json(r.data),
                "status": r.status,
                "message": r.message,
                "instrument_id": ids(r.instrument_id),
                # Never read; refilled when a staged import is next resolved.
                "dedupe_hash": None,
            }
            for b in data.import_batches
            for r in b.rows
        ],
    )
    await repo.insert(
        Transaction,
        [
            {
                "id": ids.one(t.id),
                "account_id": ids.one(t.account_id),
                "type": t.type,
                "trade_date": t.trade_date,
                "instrument_id": ids(t.instrument_id),
                "quantity": t.quantity,
                "price": t.price,
                "amount": t.amount,
                "currency": t.currency,
                "book_cost": t.book_cost,
                "description": t.description,
                "external_id": t.external_id,
                "dedupe_hash": ledger.dedupe_hash(
                    account_id=ids.one(t.account_id),
                    trade_date=t.trade_date,
                    tx_type=t.type,
                    instrument_id=ids(t.instrument_id),
                    quantity=t.quantity,
                    amount=t.amount,
                    currency=t.currency,
                ),
                "link_id": links[t.link_id] if t.link_id is not None else None,
                "execution_order": t.execution_order,
                "import_batch_id": ids(t.import_batch_id),
                "created_at": t.created_at,
            }
            for t in data.transactions
        ],
    )
    await repo.insert(
        Scenario,
        [
            {
                "id": ids.one(s.id),
                "name": s.name,
                "is_default": s.is_default,
                "params": ids.json(s.params),
                "snapshot": ids.json(s.snapshot),
                "snapshot_at": s.snapshot_at,
                "created_at": s.created_at,
            }
            for s in data.scenarios
        ],
    )
    await db.flush()
    return ImportSummary(
        people=len(data.people),
        accounts=len(data.accounts),
        instruments=len(data.instruments),
        transactions=len(data.transactions),
        import_batches=len(data.import_batches),
        scenarios=len(data.scenarios),
        needs_credentials=sorted(
            p.name for p in data.providers if p.integration is not ProviderIntegration.NONE
        ),
    )
