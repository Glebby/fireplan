import type {
  AccountKind,
  AssetClass,
  ImportField,
  ImportRowStatus,
  ImportSource,
  InstrumentKind,
  PriceSource,
  ProviderIntegration,
  SymbolSource,
  TransactionType,
  Wrapper,
} from "@fireplan/api-client";

export const WRAPPER_LABELS: Record<Wrapper, string> = {
  isa: "ISA",
  lisa: "Lifetime ISA",
  sipp: "SIPP",
  workplace_dc: "Workplace pension",
  gia: "General account",
  cash: "Cash",
  db_pension: "DB pension",
  property: "Property",
  other: "Other",
};

export const WRAPPER_ORDER: Wrapper[] = [
  "isa", "lisa", "sipp", "workplace_dc", "gia", "cash", "db_pension", "property", "other",
];

export const PROVIDER_INTEGRATION_LABELS: Record<ProviderIntegration, string> = {
  none: "None",
  ajbell: "AJ Bell",
  hl: "Hargreaves Lansdown",
  ibkr: "Interactive Brokers",
};

export const ACCOUNT_KIND_LABELS: Record<AccountKind, string> = {
  ledger: "Transactions",
  manual: "Manual valuations",
};

export const TX_TYPE_LABELS: Record<TransactionType, string> = {
  buy: "Buy",
  sell: "Sell",
  dividend: "Dividend",
  interest: "Interest",
  fee: "Fee",
  deposit: "Deposit",
  withdrawal: "Withdrawal",
  fx: "Currency conversion",
  transfer_in: "Transfer in",
  transfer_out: "Transfer out",
  opening_position: "Opening position",
  split: "Split / consolidation",
  conversion_out: "Conversion out",
  conversion_in: "Conversion in",
  cash_adjustment: "Cash adjustment",
};

export const ASSET_CLASS_LABELS: Record<AssetClass, string> = {
  uk_equity: "UK equity",
  global_equity: "Global equity (developed)",
  em_equity: "Emerging-market equity",
  uk_gilts: "UK gilts",
  uk_index_linked_gilts: "UK index-linked gilts",
  global_bonds: "Global bonds (hedged)",
  corporate_bonds: "Corporate bonds",
  cash: "Cash",
  property: "Property",
  commodities: "Commodities",
  other: "Other",
};

export const INSTRUMENT_KIND_LABELS: Record<InstrumentKind, string> = {
  etf: "ETF",
  fund: "Fund",
  stock: "Stock",
  bond: "Bond",
  other: "Other",
};

export const PRICE_SOURCE_LABELS: Record<PriceSource, string> = {
  yahoo: "Yahoo Finance",
  eodhd: "EODHD",
  manual: "Manual",
};

export const SYMBOL_SOURCE_LABELS: Record<SymbolSource, string> = {
  yahoo: "Yahoo",
  eodhd: "EODHD",
  csv: "CSV import",
  ajbell: "AJ Bell",
  hl: "HL",
  ibkr: "IBKR",
};

export const IMPORT_FIELD_LABELS: Record<ImportField, string> = {
  date: "Date",
  type: "Type",
  isin: "ISIN",
  symbol: "Symbol",
  name: "Name",
  quantity: "Quantity",
  price: "Price",
  amount: "Amount",
  currency: "Currency",
  external_id: "Transaction ID",
  description: "Description",
};

export const IMPORT_STATUS_LABELS: Record<ImportRowStatus, string> = {
  new: "New",
  duplicate: "Duplicate",
  unmapped: "Unmapped",
  error: "Error",
  ignored: "Ignored",
  held: "Held",
};

export const IMPORT_SOURCE_LABELS: Record<ImportSource, string> = {
  generic_csv: "Generic CSV",
  ajbell: "AJ Bell transaction history",
  ajbell_portfolio: "AJ Bell holdings (portfolio)",
  hl: "HL transaction history",
  hl_portfolio: "HL holdings",
  ibkr: "IBKR Flex Query (XML)",
};

/** Holdings snapshots are reconciled against the ledger rather than added to it. */
export const SNAPSHOT_SOURCES: ReadonlySet<ImportSource> = new Set<ImportSource>(["ajbell_portfolio", "hl_portfolio"]);

/** Row statuses as worded for holdings files. */
export const SNAPSHOT_STATUS_LABELS: Record<ImportRowStatus, string> = {
  ...IMPORT_STATUS_LABELS,
  new: "Change",
  duplicate: "Matches",
};

export function options<T extends string>(labels: Record<T, string>, order?: T[]) {
  const keys = order ?? (Object.keys(labels) as T[]);
  return keys.map((value) => ({ value, label: labels[value] }));
}
