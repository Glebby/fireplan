# Interactive Brokers: Flex Query setup

fireplan imports IBKR activity from an **Activity Flex Query** in XML. You can upload the file
(Imports > Upload), or let fireplan fetch it every evening through IBKR's Flex Web Service
([below](#sync-every-evening-flex-web-service)). Both use the same query. The import rules are
in ADR 0008 ("Interactive Brokers Flex Query XML", "IBKR Flex Web Service sync").

## Create the query

In IBKR's Client Portal: **Performance & Reports > Flex Queries**, then **Activity Flex Query >
Create** (+).

1. **Query name**: anything, e.g. `fireplan`.
2. **Sections**: tick each one below and choose **Select All** for its fields. Unused fields are
   ignored, and all fields keep the query working when fireplan starts using more of them.

   | Section | Options |
   | --- | --- |
   | Account Information | |
   | Cash Report | Currency breakout |
   | Open Positions | Summary |
   | Trades | Executions |
   | Corporate Actions | |
   | Cash Transactions | Detail (every type: deposits/withdrawals, dividends, withholding tax, broker interest, other fees, commission adjustments, payment in lieu, ...) |
   | Transfers | |
   | Financial Instrument Information | |

3. **Delivery configuration**:
   - Accounts: all the accounts you want to track (each becomes its own statement in the file).
   - Models: Optional. Format: **XML**. Period: **Last 365 Calendar Days**.
4. **General configuration**:
   - Date format **yyyyMMdd**, time format **HHmmss**, date/time separator **; (semi-colon)**.
   - Profit and loss: Default. Include canceled trades: No. Include currency rates: No.
   - Include audit trail fields: No. Display account alias in place of account ID: **No**.
   - Breakout by day: No.
5. Save. Note the query's **ID** (shown in the list of queries): the scheduled sync needs it.

## Import your history

A Flex Query covers at most 365 days, so older history takes one run per year. In the query list,
run it with a **custom date range** (one year at a time, back to when the account was opened) and
upload each file into the account. Overlapping files are fine: rows are deduplicated by IBKR's
transaction IDs.

- The first upload into an account saves the file's IBKR account ID (`U1234567`) on it. A file
  with statements for several IBKR accounts needs the ID set on each account first (edit the
  account, "IBKR account ID").
- The preview compares IBKR's own end-of-period positions and cash with what the ledger would
  hold, and warns about each difference.
- Instruments are matched by ISIN and exchange ticker. Map any unknown one once; fireplan
  remembers it.

## Sync every evening (Flex Web Service)

Once the history is in, fireplan can fetch the query's statement itself, with the evening
market-data refresh (`FIREPLAN_DAILY_REFRESH_CRON`, 22:30 London time by default).

1. **Get a token.** On the same page as the query (**Performance & Reports > Flex Queries**),
   open **Flex Web Service Configuration** (the gear icon). Enable the service and generate a
   token.
   - **Expiry**: IBKR asks how long the token is valid (up to a year). When it expires, the sync
     fails with "The Flex token has expired". Generate a new one and save it in fireplan.
   - **IP restriction** (optional): if you restrict the token to an IP address, use the public
     address of the machine fireplan runs on, or every sync fails with "IBKR refused this
     server's IP address".
2. **Save it in fireplan.** Settings > Providers: on your Interactive Brokers provider choose
   **Set up sync** (admins only), and enter the token and the query's ID. They are stored
   encrypted with `FIREPLAN_SECRET_KEY` and never shown again. If that key changes, save them
   again. **Test** asks IBKR to generate the statement, which checks both.
3. **Link the accounts.** Each fireplan account held with this provider needs its IBKR account ID
   (`U1234567`). A first upload sets it, or edit the account. A statement for an ID no account has
   is skipped, and the job run counts it as `unmatched statements`.

Every sync, and **Sync now** on the provider, then:

- fetches the statement (IBKR can take up to a minute or two to generate it), and stages each
  account's part as an import, exactly as an upload would be;
- **commits it automatically when every row resolves**: new rows are added, and duplicates of
  rows already in the ledger are skipped. A statement with nothing new leaves no import behind;
- otherwise leaves it in **Imports**, marked "Sync needs review". Map the instruments, or commit
  with the error rows skipped. Until then, later syncs add their statements to that import (up to
  20). Error rows you've skipped once don't hold up later syncs: the query covers a year, so the
  same unsupported row (an option trade, say) is in every statement. Unmapped instruments do:
  map them once;
- doesn't bring back what you removed: if you undo an import, its rows are "held" in later
  statements, which wait in Imports for you. Commit to add them back, or tick "Leave out" to
  leave them out for good (later syncs then commit without asking again);
- records an `IBKR sync` job run (dashboard, Market data) with what it did, or why it failed.

A token may make only about ten requests a minute. If IBKR answers "too many requests",
fireplan waits and tries again, then gives up until the next sync. One sync per provider runs at
a time: if you press **Sync now** just as the evening sync starts, the later of the two fails
with "already running", and that's fine, since the other one fetches the same statement.

## Not supported yet

Options, futures, bonds and other non-share asset categories, corporate actions other than
splits, transfers of positions between brokers, and refunds of fees are shown as error rows, so
nothing is imported silently wrong. They will be added as samples show what they look like.
IBKR's sales tax (VAT on fees, usually fractions of a penny) isn't in any row of the query, so
the cash check tolerates differences under 0.01.
