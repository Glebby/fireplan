# Interactive Brokers: Flex Query setup

fireplan imports IBKR activity from an **Activity Flex Query** in XML. You can upload the file
(Imports > Upload) or, later, let fireplan fetch it on a schedule through IBKR's Flex Web
Service. Both use the same query. The import rules are in ADR 0008 ("Interactive Brokers Flex
Query XML").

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

## Not supported yet

Options, futures, bonds and other non-share asset categories, corporate actions other than
splits, transfers of positions between brokers, and refunds of fees are shown as error rows, so
nothing is imported silently wrong. They will be added as samples show what they look like.
IBKR's sales tax (VAT on fees, usually fractions of a penny) isn't in any row of the query, so
the cash check tolerates differences under 0.01.
