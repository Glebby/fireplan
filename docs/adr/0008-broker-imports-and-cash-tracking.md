# ADR 0008 — Broker imports and cash tracking

**Status:** accepted · 2026-12 (M4)

Implementation choices for M4 (spec §4 "Import", decisions 15, 34, 41, 51), agreed with the user
on 2026-12-21/22. Amends ADR 0006 (cash balances).

## Decision

### Cash tracking per account
- Broker exports often contain **trades only** (AJ Bell's transaction history has no
  subscriptions, dividends, interest or fees). Always tracking cash would turn every buy into
  negative cash.
- An account therefore **tracks cash from the date of its first cash event**: a deposit,
  withdrawal, cash transfer, opening cash balance or `cash_adjustment` (see
  `holdings.cash_tracked_from`). This is derived from the ledger; there is no flag to set.
- **Before that date** the account's cash is unknown, so every cash amount counts as money
  entering or leaving the account: a buy is a contribution, a sale or dividend a withdrawal. The
  account's value is its holdings alone. The materialised daily valuations and planner pots follow
  the same rule.
- New ledger type **`cash_adjustment`**: no instrument or quantity, any amount (including 0). It
  counts as an external flow. The **"Set cash balance"** tool
  (`POST /accounts/{id}/cash-balance`) adds one for the difference between the balance fireplan
  derives for that day and the one the broker shows. On an untracked account it starts tracking on
  that date, even with a zero difference. Adjustment rows can be deleted but not edited.
- This mirrors established trackers (e.g. Capitally's "enable cash tracking from the first cash
  balance").

### Import formats
- An import batch has a **source** (`generic_csv`, `ajbell`, `hl`, ...). The format is **detected from
  the header** (broker formats first, else the generic column-mapped importer) and can be switched
  in the preview. Broker parsers (`fireplan.portfolio.brokers`) produce the same normalised rows as
  the generic parser.
- Rows can be **ignored**: recognised, shown in the preview with the reason, never committed, and
  they don't block the commit. AJ Bell's `ERI Distribution` rows (notional excess reportable
  income) are ignored, per decision 34.
- **Instruments without an ISIN or ticker** are keyed by name. Mappings are remembered per source
  (`instrument_symbols.source = ajbell`, symbols up to 200 characters).
- For such names the preview **suggests** household instruments and catalogue lines (token overlap
  weighted by rarity, string similarity, share class and line currency). **Nothing is mapped
  automatically**: the user confirms each one. Picking a catalogue line adds it to the household's
  instruments first.
- A broker's price column may be in a different unit from the instrument's quote currency (AJ
  Bell always gives pounds). Parsers state the price currency, and the commit converts GBP ↔ GBX
  or drops the (informational) price.

- The preview shows the **effect on the account**: its calculated value now (exactly as on the
  account page) and after committing the new rows, per-instrument units, the cash after (or "not
  tracked"), and warnings for negative holdings, negative tracked cash, unpriced instruments and
  rows left out. "After" may use the staged rows' trade prices for unpriced instruments.

### Mappings: identifiers, creation, checks
- An **exchange ticker** in a file (AJ Bell's `LSE:VUSA`) is an identifier like an ISIN: it matches
  a household instrument with that Yahoo symbol, and a catalogue line with that ticker is offered
  first (score 100). Saved mappings still take priority over ISINs and tickers.
- **Create instruments** (one click) covers unmapped keys with an ISIN or a ticker, and names that
  nothing resembles: catalogue line if known, else a Yahoo symbol for an LSE ticker, else named after
  the file with manual prices, asset class `other` and kind `etf` when the name says ETF. Names with
  suggestions are created only one by one ("Create new"), which also works for an already mapped
  name (it replaces the saved mapping).
  *Amended by ADR 0009:* every key is **looked up online first** (ISIN, else exchange ticker, else
  name). After the catalogue, the best online listing supplies the instrument; only when nothing is
  found is it created from the file, now with an asset class **guessed from the name** (flagged
  until saved) instead of `other`. Online name matches count as suggestions. Exact identifier hits
  (one LSE sterling listing) are mapped automatically during staging.
- The preview lists every **mapped** name with "Change". It warns when the file's ticker contradicts
  the instrument's Yahoo symbol, or when the rows' prices are more than 2.5x away from the
  instrument's market closes, its other trades, or (failing both) other names mapped to it
  (`portfolio/price_check.py`).
- A **repeated header line** (two exports pasted together) is an ignored row.

### Holdings snapshots (AJ Bell portfolio CSV)
- Uploaded on the same Imports page (`source = ajbell_portfolio`); names are the transaction
  history's descriptions plus ` (EXCHANGE:TICKER)`, so mappings are shared (`source = ajbell`).
- Each row is compared with the ledger **on the file's date** (`portfolio/snapshot.py`): `duplicate`
  ("Matches") when fireplan agrees, else `new` ("Change"). Applying adds, on that date, an
  `opening_position` (broker's proportional book cost, the file's price) for missing units, a
  `transfer_out` of units for extra ones, and a `cash_adjustment` to the broker's cash (which starts
  cash tracking). Re-applying the same file changes nothing.
- It also saves the names it resolved by ticker as mappings, and the file's prices as manual prices
  for manually priced instruments (Yahoo-priced ones are left to Yahoo). Undo removes the
  transactions; mappings and prices stay.
- The preview warns when a transaction import for the account is still staged, since its units
  would otherwise be added twice. Negative cash in the file isn't flagged (it's the broker's figure).

### Schema version check
- The API logs an error at start-up, and `/readyz` returns 503, when the database isn't at the
  code's latest migration (new code against an un-migrated dev DB otherwise fails on some write).
  Docker runs `fireplan migrate` before starting the API, so production isn't affected.

### AJ Bell transaction history
- Layout: `Date, Transaction, Description, Quantity, Price, Amount (GBP), Reference`. UTF-8 with
  a BOM, dd/mm/yyyy, newest first, unsigned amounts.
- `Purchase` → buy, `Sale` → sell, `ERI Distribution` → ignored. Any other type is an error row
  until a sample shows what it means.
- `Amount` includes dealing charges and becomes the cash amount, so the charges are part of the
  book cost. The `Price` column is a rounded average, so the charge can't be split out exactly.
- `Reference` is unique per row and becomes `external_id`, so overlapping exports dedupe.

### Preamble lines
- Some exports (HL's) start with account details, dates and totals before the header. The header
  is the first of the top 30 rows that a broker format recognises (or that the chosen format
  recognises, when switched in the preview); without one, row 1 is the header (generic CSV).
  Broker parsers also receive the preamble lines.

### Hargreaves Lansdown (agreed with the user on 2026-12-22)
- **Transaction history** (`source = hl`): `Trade date, Settle date, Reference, Description,
  Unit cost (p), Quantity, Value (£)`. Windows-1252, dd/mm/yyyy, signed values, prices in pence.
  Unlike AJ Bell it has every cash movement, so the account tracks cash from its first deposit or
  transfer in.
- Trades name the instrument only in the description: `<name> <quantity> @ <price>`, sometimes
  with a note (`<name> Fee Sale - <quantity> @ <price>`). The value's sign tells buy from sell; it
  includes charges.
- Cash rows: `Sipp Contribution` → deposit; `Sipp Transfer (BACS)` → cash `transfer_in` (money from
  other pensions); reference `MANAGE FEE` (platform fee, outstanding fees) → fee; `Interest` →
  interest; `Income Re-Investment <payer>` and `Unit Rebate Re-Investment <payer>` (loyalty bonus)
  → **dividend** on the instrument. Amounts keep the file's sign, so an unexpected sign is an error,
  not flipped. Any other row is an error until a sample shows what it means (ISA and fund-account
  exports will need more types).
- Dividend payers are short or truncated names ("Vanguard Funds Plc", "… Class B (Ac"). A payer is
  linked to the **one** instrument name traded in the same file that starts with its words
  (trailing share-class marks dropped, the last word may be cut short). Otherwise it stays a name
  of its own to map. Only names in the file are candidates, and the result is still a name the
  user maps, so this doesn't break "nothing is mapped automatically".
- Only deal references (`B…`, `S…`) are unique; they become `external_id`. Fee, interest, transfer
  and dividend rows repeat theirs (`MANAGE FEE`, `INTEREST`, `BACS`, `DRIB…`), so they dedupe by
  content hash.
- **Holdings** (`source = hl_portfolio`): `Code, Stock, Units held, Price (pence), Value (£),
  Cost (£), …`, with the date (`Spreadsheet created at`) and the cash in the preamble. The cash is
  **"Total cash"**, not "Amount available to invest" (which nets off money HL holds back).
  `Stock` is the transaction history's name, so mappings are shared (`source = hl`). `Code` is the
  LSE ticker for shares, trusts and ETFs (an identifier, like AJ Bell's `LSE:VUSA`), else a SEDOL
  for funds (kept on the row for reference; not used to match yet). The totals line and the closing
  note are ignored rows. Reconciled like AJ Bell's holdings file.

### Providers (agreed with the user on 2026-12-23)
- A household-scoped **`providers`** table (`name`, unique per household ignoring case: checked by
  the API and backed by a unique index on `(household_id, lower(name))`, migration `0008`; `integration` none/ajbell/hl/ibkr; `credentials_encrypted`, used
  for IBKR's Flex token and query ID) replaces the free-text `accounts.provider` with
  `accounts.provider_id`. Migration `0007` creates one provider per distinct name per household
  (trimmed, case-insensitive) and sets the integration when the name is a built-in broker's.
- The **built-in list** (`portfolio/providers.py`) holds only the integrated brokers: AJ Bell,
  Hargreaves Lansdown, Interactive Brokers. Anything else is a custom provider. Picking a built-in
  in the account form creates the household's provider.
- A provider that accounts use can't be deleted (409). The FK is `NO ACTION` rather than
  `RESTRICT`, so deleting a household, which cascades to both tables, still works. Races past the
  API's checks (an account linked while its provider is deleted) answer 409/422, not 500.
- Managed in Settings > Providers (rename, change integration, delete unused) and picked in the
  account form. When detecting an upload's format, the account's integration's formats are tried
  first.

### Interactive Brokers Flex Query XML (agreed with the user on 2026-12-26)
- **Upload** (`source = ibkr`): an Activity Flex Query in XML, set up as in
  [`docs/ibkr-flex-setup.md`](../ibkr-flex-setup.md). Detected by its root element
  (`FlexQueryResponse`), not by a CSV header. Parsed with `defusedxml`, and DTDs are refused.
- **Routing**: accounts have an optional, household-unique `broker_account_id` (IBKR `U1234567`,
  migration `0009`). An upload stages the file's statement for that ID. An account without one
  takes the ID of a single-statement file, unless another account has it. A multi-statement file
  needs the ID set first. Statements for other IDs in the file are listed in the preview, and
  each is uploaded into its own account. The scheduled sync (#13) makes one batch per account.
- **Rows**: trades in STK/FUND → buy/sell with IBKR's `netCash` as the amount (so commission is in
  the book cost), the price in the trade currency. Currency trades (`assetCategory CASH`, e.g.
  `GBP.USD`, including automatic conversions) → two **linked `fx` legs**
  (`external_id <transactionID>:<currency>`). A commission on a currency trade is a fee. Legs are
  committed together or not at all: if one isn't new, the other is an error. Cash transactions:
  deposits/withdrawals by sign; broker and bond interest → interest; dividends and payments in lieu
  → dividend on the instrument; withholding tax → fee on the instrument; other fees and commission
  adjustments → fee. Corporate actions FS/RS → split, unless the ISIN changes. Cancelled trades are
  ignored rows. Other asset categories, cash transaction types, corporate actions and transfers are
  error rows until a sample shows them.
- **Fees charged and reversed**: IBKR charges and immediately waives some market-data fees (−0.02
  and +0.02 on the same day, same description). Such pairs are ignored rows. If the charge is
  already in the ledger (imported before the waiver existed), the waiver is an error row asking to
  delete that fee. A positive fee left over, or a positive commission, is an error: a fee is
  never positive in the ledger.
- **Strictness**: dates must be `yyyyMMdd` (or `yyyy-MM-dd`), because IBKR's day- and month-first
  formats are ambiguous. The account ID must look like an account number, not an alias. Trades
  need `netCash` or `proceeds`, and currency trades need a transaction ID. Splits with a cash
  amount, or in several rows (units removed and reissued), are errors. Every importable row needs
  a transaction ID (the dedupe key), and splits an action ID. More than 20,000 rows in a file is
  refused, like CSV files, as is a file with two statements for one account. Figures beyond
  `NUMERIC(20,6)` are row errors.
- **Incomplete reports** (Open Positions without summary rows or quantities, Cash Report rows
  without ending cash) aren't compared, and the preview says why. The Cash Report's base summary
  stands in for per-currency rows only when every trade and cash row is in the base currency
  (IBKR leaves the breakout out then). Positions are summed per fireplan instrument.
- **Commit** re-checks that the account's IBKR ID still matches the staged statement, and keeps
  the file's order within a day (by time, splits first) in the transactions' creation times.
- **Same-day order**: the ledger replay applies a split first on its day (effective from the start
  of the day), whatever order the transactions were added in. This applies to every account.
- **Dedupe** on IBKR's `transactionID` (`external_id`), so overlapping statements and later syncs
  don't double-count. Amounts with 7 decimal places (FX proceeds) are rounded half-even to 6.
- **Instruments** are matched by ISIN and exchange ticker: IBKR's London exchanges (`LSE`,
  `LSEETF`, ...) are LSE, so `VUSA` on `LSEETF` is Yahoo's `VUSA.L`. Mappings are remembered under
  `source = ibkr`, keyed by listing: the exchange-qualified ticker (`LSE:VUSA`), else IBKR's
  contract ID, else the ISIN. Lines sharing an ISIN (a GBP and a USD listing) are therefore
  separate instruments, and a row with a listing is matched to its own line before any ISIN
  mapping. A ticker or name match that contradicts the row's ISIN is skipped. Security rows
  with only a bare ticker are errors. Dividend, tax and corporate-action rows take the security's name and listing
  currency from the SecuritiesInfo section, not from the payment. Withholding tax without a
  security (on credit interest) is an account-level fee.
- **Reconciliation**: the batch keeps the statement's open positions (`SUMMARY` level) and ending
  cash per currency. The preview compares them with the ledger after committing, on the
  statement's last day, and warns about each difference. A missing Open Positions or Cash Report
  section is reported rather than compared as empty. Cash the ledger doesn't track yet (no
  deposits before the statement's end) is reported too. Cash differences under 0.01 are not
  reported: IBKR's sales tax (VAT on fees, fractions of a penny) is in its cash report but in no
  row of the query. The user's real statements (2022 to 2026) reconcile exactly otherwise.

### Several files in one import (#19)
Some providers export a year at a time, so an import batch holds one or more files
(`import_files`, each with its original bytes) and has one preview, commit and undo.
- **One format**: every file must be detected (or set) as the same source; a mixed set is
  refused. Holdings snapshots (AJ Bell / HL portfolio exports) stay one file per import.
- **Combined rows**: each file is parsed on its own. With several files, their rows are sorted by
  date (stable, so in upload order on a tie), with splits first on a day and, for IBKR, by
  execution time. Each row keeps its file and its row number in that file.
- **Overlaps**: rows with a broker ID are one row across files. Rows without one (AJ Bell, HL,
  generic CSV) are deduplicated by content: for each identical row, the batch keeps as many copies
  as the file with the most of them, less those already in the ledger. Overlapping exports count
  shared rows once, and genuine repeats within one file are kept. IBKR fees are paired with
  their same-day reversals once for the whole batch (each fee by transaction ID), so a charge in
  one file and its reversal in another are both skipped.
- **IBKR**: every file is routed by the account's IBKR ID. A first upload into an account without
  one needs every file to be for the same IBKR account. Each statement is compared with the ledger
  after the whole batch, on that statement's own end date, and notes name the file.
- **Editing**: files can be added (in the batch's format) or removed while the batch is staged;
  the preview is recalculated. The last file can't be removed: the batch is discarded instead.
  Limits: 5 MB per file, 20 files and 20,000 rows per batch.

### IBKR Flex Web Service sync (#13; agreed with the user on 2026-12-23 and 2026-12-31)
- **Credentials**: the Flex token and Activity Flex Query ID are saved on the IBKR provider
  (`providers.credentials_encrypted`, `SecretBox` with a key derived from `FIREPLAN_SECRET_KEY`).
  Only admins save or delete them (`PUT/DELETE /providers/{id}/credentials`); the API only says
  whether they're saved (`has_credentials`), and nothing logs them. Leaving the IBKR integration
  deletes them. `POST …/credentials/test` sends IBKR's first request (SendRequest) and answers 409
  with the reason when IBKR refuses.
- **Client** (`portfolio/flex.py`): SendRequest at `ndcdyn.interactivebrokers.com`, then
  GetStatement polled until the statement is ready (for about three and a half minutes at most). Statement URLs are
  accepted only on an `https` IBKR host, since the token goes with them. Transient errors (1018
  "too many requests", 1019 "in progress", server busy) are retried. Every IBKR error code gets
  its own safe message, stored on the job run.
- **When**: with the evening refresh (`daily`: each household's providers with credentials,
  before prices and revaluation), and **Sync now** (`POST /providers/{id}/sync`, the `ibkr_sync`
  job, then FX, prices and revaluation if it added anything). Each run is an `ibkr_sync` job run.
- **Routing**: the statement for each IBKR ID goes to the household's ledger account held with
  that provider and having that `broker_account_id`. Statements for other IDs are counted
  (`unmatched_statements`), not imported.
- **Staging is the upload's**: the file becomes an import batch (`import_batches.origin = sync`,
  migration `0012`) staged with the upload code, online lookups and auto-mapping included.
- **Auto-commit** when every row resolves. Error rows the user already skipped don't count:
  rows (by IBKR transaction or action ID, else raw attributes) that are error rows of a committed
  IBKR batch in that account (user decision, 2026-12-31: the query covers a year, so an
  unsupported row would otherwise hold up every sync for a year). Skipped *unmapped* rows still
  block: instruments must be mapped (user decision, 2026-12-31). A batch with no new rows is
  deleted rather than kept.
- **Undo sticks** (user decisions, 2026-12-31): in a staged sync import, new rows that were in
  an undone IBKR import of the account are `held` (row status). That includes undone imports
  that were then discarded: discarding one keeps its rows' keys in `sync_holds`. Held rows keep
  the import waiting. Committing it as it is adds them back (the preview's effect includes them);
  `skip_held` ("Leave out", separate from skipping errors) leaves them out, and skipped held rows
  (held rows of a committed import) stop blocking later syncs, like skipped error rows, while
  still staying out. Undone sync imports are held the same way, so re-committing one doesn't
  bring back rows left out of it. Discarding a staged sync import that was never committed holds
  nothing.
- **Storage** (user decision, 2026-12-31): a year's statement every day is mostly duplicates, so
  committing a sync batch deletes its duplicate and ignored rows and keeps their counts in
  `options` (the file is kept, decision 51). The Imports list counts rows in the database.
- **Limits**: one sync per provider at a time (a transaction-scoped advisory lock; a second one
  fails with "already running"). A statement may be at most 5 MB, as an upload. Only admins may
  move a provider with saved credentials off IBKR (that deletes them).
- **Otherwise** the batch stays staged and is flagged in Imports ("Sync needs review"). Later
  syncs add their file to that batch (up to the 20-file limit, then the run fails asking for a
  review), so there's one batch to review per account.

### Other M4 decisions
- **Instrument merge** has two tools: *merge duplicates* (repoint everything from A to B and
  delete A) and a dated *conversion* A→B with a ratio that carries book cost and isn't a
  contribution (a new linked ledger type). Built in #35.

## Consequences
- Accounts that had buys without deposits change value: they're now worth their holdings, with no
  negative cash, and their net contributions include the purchases.
- A trades-only account whose sale proceeds stayed in the account is understated until its cash
  balance is set.
- Dividends and fees missing from a trades-only export are simply absent; returns computed from
  such an account exclude them.
