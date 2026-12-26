"""`fireplan seed-demo`: a fictional household for development, screenshots, demos and tests.

Everything is deterministic (fixed random seed) and works offline: the demo instruments use
generated manual prices, so the worker never fetches or overwrites them. All accounts are in
GBP/GBX, so no FX rates are needed (FX rates are global and are never seeded).
"""

from __future__ import annotations

import math
import random
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from fireplan.models import (
    Account,
    AccountKind,
    AccountValuation,
    Household,
    Instrument,
    InstrumentAllocation,
    InstrumentSymbol,
    Person,
    Price,
    PriceSource,
    Provider,
    SymbolSource,
    Tag,
    TaxRegion,
    Transaction,
    TransactionType,
    User,
    UserRole,
    Wrapper,
)
from fireplan.portfolio import catalogue
from fireplan.portfolio.ledger import LedgerEntry, dedupe_hash, validate
from fireplan.portfolio.service import recompute_daily_valuations

D = Decimal
ZERO = Decimal(0)
CENT = D("0.01")
T = TransactionType
YEARS = 3


class DemoExists(Exception):
    pass


@dataclass(frozen=True)
class _Walk:
    start: Decimal
    drift: float  # annual
    vol: float  # annual


# Start price (in the line's currency), drift and volatility for each demo instrument.
_WALKS = {
    "VWRP": _Walk(D("98"), 0.07, 0.15),
    "VWRL": _Walk(D("104"), 0.07, 0.15),
    "VAGS": _Walk(D("23.5"), 0.02, 0.05),
    "LS60": _Walk(D("215"), 0.05, 0.09),
    "CSH2": _Walk(D("10520"), 0.045, 0.004),
    "SGLN": _Walk(D("3650"), 0.06, 0.14),
}


def _weekdays(start: date, end: date) -> list[date]:
    days, day = [], start
    while day <= end:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


def _month_starts(start: date, end: date) -> list[date]:
    out, y, m = [], start.year, start.month
    while (first := date(y, m, 1)) <= end:
        if first >= start:
            out.append(first)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _price_series(rng: random.Random, walk: _Walk, days: list[date]) -> dict[date, Decimal]:
    dt = 1 / 252
    level = float(walk.start)
    out: dict[date, Decimal] = {}
    for day in days:
        shock = rng.gauss(0, 1) * walk.vol * math.sqrt(dt)
        level *= math.exp((walk.drift - walk.vol**2 / 2) * dt + shock)
        out[day] = D(str(round(level, 4)))
    return out


class _Builder:
    def __init__(self, db: AsyncSession, household_id: uuid.UUID, rng: random.Random) -> None:
        self.db = db
        self.household_id = household_id
        self.rng = rng
        self.prices: dict[uuid.UUID, dict[date, Decimal]] = {}

    def price_on(self, instrument: Instrument, day: date) -> Decimal:
        series = self.prices[instrument.id]
        while day not in series:
            day -= timedelta(days=1)
        return series[day]

    def tx(
        self,
        account: Account,
        tx_type: TransactionType,
        day: date,
        *,
        amount: Decimal = ZERO,
        instrument: Instrument | None = None,
        quantity: Decimal | None = None,
        price: Decimal | None = None,
        book_cost: Decimal | None = None,
    ) -> None:
        iid = instrument.id if instrument else None
        error = validate(LedgerEntry(tx_type, iid, quantity, amount, book_cost))
        assert error is None, error
        self.db.add(
            Transaction(
                household_id=self.household_id,
                account_id=account.id,
                type=tx_type,
                trade_date=day,
                instrument_id=iid,
                quantity=quantity,
                price=price,
                amount=amount,
                currency=account.currency,
                book_cost=book_cost,
                dedupe_hash=dedupe_hash(
                    account_id=account.id,
                    trade_date=day,
                    tx_type=tx_type,
                    instrument_id=iid,
                    quantity=quantity,
                    amount=amount,
                    currency=account.currency,
                ),
            )
        )

    def buy(self, account: Account, instrument: Instrument, day: date, budget: Decimal) -> Decimal:
        """Buys whole units for up to `budget` (account currency GBP); returns the cost."""
        price = self.price_on(instrument, day)
        price_gbp = price / 100 if instrument.currency == "GBX" else price
        units = (budget / price_gbp).to_integral_value(rounding=ROUND_DOWN)
        if units <= 0:
            return D(0)
        cost = (units * price_gbp).quantize(CENT)
        self.tx(
            account, T.BUY, day, amount=-cost, instrument=instrument, quantity=units, price=price
        )
        return cost


async def seed_demo(
    db: AsyncSession, *, email: str, replace: bool = False, today: date | None = None
) -> uuid.UUID:
    """Creates the demo household with an admin user `email`. Returns the household id."""
    email = email.strip().lower()
    today = today or date.today()
    existing = await db.scalar(select(User).where(User.email == email))
    if existing is not None:
        if not replace:
            raise DemoExists(f"{email} already belongs to a household")
        await db.delete(await db.get_one(Household, existing.household_id))
        await db.flush()

    rng = random.Random(2026)  # noqa: S311 - demo data, not security
    start = date(today.year - YEARS, today.month, 1)

    household = Household(name="Demo household (fictional)")
    db.add(household)
    await db.flush()
    hid = household.id
    db.add(User(household_id=hid, email=email, name="Demo admin", role=UserRole.ADMIN))
    alex = Person(
        household_id=hid,
        name="Alex Example",
        date_of_birth=date(1980, 5, 14),
        tax_region=TaxRegion.RUK,
        is_primary=True,
    )
    sam = Person(
        household_id=hid,
        name="Sam Example",
        date_of_birth=date(1983, 9, 2),
        tax_region=TaxRegion.SCOTLAND,
    )
    long_term = Tag(household_id=hid, name="Long term")
    bridge = Tag(household_id=hid, name="Bridge")
    db.add_all([alex, sam, long_term, bridge])
    await db.flush()

    # Instruments from the catalogue, with generated manual prices.
    b = _Builder(db, hid, rng)
    days = _weekdays(start, today)
    inst: dict[str, Instrument] = {}
    for ticker, walk in _WALKS.items():
        entry = catalogue.find(ticker=ticker)
        assert entry is not None
        instrument = Instrument(
            household_id=hid,
            name=entry.name,
            isin=entry.isin,
            kind=entry.kind,
            currency=entry.currency,
            price_source=PriceSource.MANUAL,
            symbols=[
                InstrumentSymbol(
                    household_id=hid, source=SymbolSource.YAHOO, symbol=entry.yahoo_symbol
                )
            ]
            if entry.yahoo_symbol
            else [],
            allocation=[
                InstrumentAllocation(asset_class=c, weight=w) for c, w in entry.allocation.items()
            ],
        )
        db.add(instrument)
        await db.flush()
        inst[ticker] = instrument
        b.prices[instrument.id] = _price_series(rng, walk, days)
        db.add_all(
            Price(
                instrument_id=instrument.id,
                price_date=d,
                household_id=hid,
                close=p,
                source=PriceSource.MANUAL,
            )
            for d, p in b.prices[instrument.id].items()
        )

    providers: dict[str, Provider] = {}

    def account(
        name: str,
        wrapper: Wrapper,
        kind: AccountKind,
        owner: Person | None,
        provider: str,
        tags: list[Tag],
        planner: bool = True,
    ) -> Account:
        if provider and provider not in providers:
            providers[provider] = Provider(household_id=hid, name=provider)
        a = Account(
            household_id=hid,
            name=name,
            wrapper=wrapper,
            kind=kind,
            provider=providers.get(provider),
            currency="GBP",
            owner_person_id=owner.id if owner else None,
            include_in_planner=planner,
            tags=tags,
        )
        db.add(a)
        return a

    L, M = AccountKind.LEDGER, AccountKind.MANUAL
    alex_isa = account("Alex ISA", Wrapper.ISA, L, alex, "Example Invest", [long_term, bridge])
    alex_sipp = account("Alex SIPP", Wrapper.SIPP, L, alex, "Example SIPP Co", [long_term])
    sam_isa = account("Sam ISA", Wrapper.ISA, L, sam, "Example Invest", [long_term, bridge])
    gia = account("Joint GIA", Wrapper.GIA, L, None, "Example Broker", [bridge])
    alex_wp = account(
        "Alex workplace pension", Wrapper.WORKPLACE_DC, M, alex, "Example Pensions", [long_term]
    )
    sam_wp = account(
        "Sam workplace pension", Wrapper.WORKPLACE_DC, M, sam, "Example Pensions", [long_term]
    )
    savings = account("Premium savings", Wrapper.CASH, M, sam, "Example Savings", [])
    home = account("Home", Wrapper.PROPERTY, M, None, "", [], planner=False)
    await db.flush()

    first = days[0]

    def opening(acct: Account, ticker: str, units: int, cost: str) -> None:
        i = inst[ticker]
        b.tx(
            acct,
            T.OPENING_POSITION,
            first,
            instrument=i,
            quantity=D(units),
            price=b.price_on(i, first),
            book_cost=D(cost),
        )

    opening(alex_isa, "VWRP", 310, "26500")
    b.tx(alex_isa, T.OPENING_POSITION, first, amount=D("420"))
    opening(alex_sipp, "LS60", 140, "27000")
    opening(sam_isa, "VWRL", 180, "16000")
    opening(sam_isa, "VAGS", 400, "9800")
    b.tx(gia, T.DEPOSIT, first, amount=D("15000"))
    b.buy(gia, inst["CSH2"], first, D("9000"))
    b.buy(gia, inst["SGLN"], first, D("5500"))

    cash = {alex_isa.id: D("420"), alex_sipp.id: D(0), sam_isa.id: D(0)}
    for month in _month_starts(start + timedelta(days=1), today):
        day = next((d for d in days if d >= month), None)
        if day is None:
            break
        for acct, amount in ((alex_isa, D(1000)), (alex_sipp, D(600)), (sam_isa, D(500))):
            b.tx(acct, T.DEPOSIT, day, amount=amount)
            cash[acct.id] += amount
        cash[alex_isa.id] -= b.buy(alex_isa, inst["VWRP"], day, cash[alex_isa.id] - D(20))
        cash[alex_sipp.id] -= b.buy(alex_sipp, inst["LS60"], day, cash[alex_sipp.id] - D(40))
        spend = cash[sam_isa.id] - D(15)
        cash[sam_isa.id] -= b.buy(sam_isa, inst["VWRL"], day, spend * D("0.7"))
        cash[sam_isa.id] -= b.buy(sam_isa, inst["VAGS"], day, cash[sam_isa.id] - D(15))
        if month.month in (1, 4, 7, 10):
            b.tx(alex_sipp, T.FEE, day, amount=D("-24.50"))
            cash[alex_sipp.id] -= D("24.50")
            dividend = (D(180) * D("0.42")).quantize(CENT)
            b.tx(sam_isa, T.DIVIDEND, day, amount=dividend, instrument=inst["VWRL"])
            cash[sam_isa.id] += dividend
        if month.month == 12:
            b.tx(gia, T.INTEREST, day, amount=D("18.40"))

    # Manual accounts: dated valuations, step-wise in between.
    def valuations(acct: Account, value: Decimal, every_months: int, growth: float) -> None:
        for i, month in enumerate(_month_starts(start, today)):
            if i % every_months:
                continue
            db.add(
                AccountValuation(
                    household_id=hid,
                    account_id=acct.id,
                    valuation_date=month,
                    value=value.quantize(CENT),
                )
            )
            value *= D(str(round(1 + growth + rng.gauss(0, 0.01), 6)))

    valuations(alex_wp, D("86000"), 3, 0.025)
    valuations(sam_wp, D("41500"), 3, 0.022)
    valuations(savings, D("30000"), 12, 0.0)
    valuations(home, D("450000"), 12, 0.03)
    await db.flush()

    await recompute_daily_valuations(db, hid, today)
    return hid
