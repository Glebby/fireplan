import createClient from "openapi-fetch";

import type { components, paths } from "./schema";

export type { components, paths };

type Schemas = components["schemas"];
export type AuthProviders = Schemas["AuthProviders"];
export type Me = Schemas["MeOut"];
export type User = Schemas["UserOut"];
export type Household = Schemas["HouseholdOut"];
export type HouseholdUpdate = Schemas["HouseholdUpdate"];
export type Invitation = Schemas["InvitationOut"];
export type Person = Schemas["PersonOut"];
export type PersonCreate = Schemas["PersonCreate"];
export type PersonUpdate = Schemas["PersonUpdate"];
export type TaxRegion = Schemas["TaxRegion"];
export type UserRole = Schemas["UserRole"];

// Portfolio
export type Account = Schemas["AccountOut"];
export type AccountCreate = Schemas["AccountCreate"];
export type AccountUpdate = Schemas["AccountUpdate"];
export type AccountKind = Schemas["AccountKind"];
export type Wrapper = Schemas["Wrapper"];
export type Tag = Schemas["TagOut"];
export type Provider = Schemas["ProviderOut"];
export type ProviderRef = Schemas["ProviderRefOut"];
export type ProviderCreate = Schemas["ProviderCreate"];
export type ProviderUpdate = Schemas["ProviderUpdate"];
export type ProviderCredentialsIn = Schemas["ProviderCredentialsIn"];
export type ProviderIntegration = Schemas["ProviderIntegration"];
export type BuiltinProvider = Schemas["BuiltinProviderOut"];
export type Instrument = Schemas["InstrumentOut"];
export type InstrumentCreate = Schemas["InstrumentCreate"];
export type InstrumentUpdate = Schemas["InstrumentUpdate"];
export type InstrumentKind = Schemas["InstrumentKind"];
export type CatalogueEntry = Schemas["CatalogueEntryOut"];
export type InstrumentLookup = Schemas["InstrumentLookupOut"];
export type LookupHit = Schemas["LookupHitOut"];
export type OnlineRef = Schemas["OnlineRef"];
export type AssetClass = Schemas["AssetClass"];
export type PriceSource = Schemas["PriceSource"];
export type SymbolSource = Schemas["SymbolSource"];
export type Price = Schemas["PriceOut"];
export type Transaction = Schemas["TransactionOut"];
export type TransactionIn = Schemas["TransactionIn"];
export type TransactionType = Schemas["TransactionType"];
export type FxConversionIn = Schemas["FxConversionIn"];
export type TransferIn = Schemas["TransferIn"];
export type Valuation = Schemas["ValuationOut"];
export type AccountHoldings = Schemas["AccountHoldingsOut"];
export type CashBalanceIn = Schemas["CashBalanceIn"];
export type CashBalanceResult = Schemas["CashBalanceResultOut"];
export type Holding = Schemas["HoldingOut"];
export type PortfolioSummary = Schemas["PortfolioSummaryOut"];
export type PortfolioSeries = Schemas["PortfolioSeriesOut"];
export type SeriesPoint = Schemas["SeriesPointOut"];
export type PortfolioReturns = Schemas["PortfolioReturnsOut"];
export type PeriodReturn = Schemas["PeriodReturnOut"];
export type ReturnPeriod = Schemas["Period"];
export type PortfolioAllocation = Schemas["PortfolioAllocationOut"];
export type AllocationSlice = Schemas["AllocationSliceOut"];
export type MergedHoldings = Schemas["MergedHoldingsOut"];
export type MergedHolding = Schemas["MergedHoldingOut"];
export type MergedCash = Schemas["MergedCashOut"];
export type ManualHolding = Schemas["ManualHoldingOut"];
export type PortfolioIncome = Schemas["PortfolioIncomeOut"];
export type HouseholdImport = Schemas["HouseholdImportOut"];
export type IncomeMonth = Schemas["IncomeMonthOut"];
export type JobRun = Schemas["JobRunOut"];

// Corporate actions
export type ApplySplitIn = Schemas["ApplySplitIn"];
export type ApplySplitOut = Schemas["ApplySplitOut"];
export type MergePreviewOut = Schemas["MergePreviewOut"];
export type MergeInstrumentIn = Schemas["MergeInstrumentIn"];
export type MergeResultOut = Schemas["MergeResultOut"];
export type ConversionIn = Schemas["ConversionIn"];
export type ConversionOut = Schemas["ConversionOut"];

// Imports
export type ImportBatch = Schemas["ImportBatchOut"];
export type ImportPreview = Schemas["ImportPreviewOut"];
export type ImportEffect = Schemas["ImportEffectOut"];
export type ImportRow = Schemas["ImportRowOut"];
export type ImportRowStatus = Schemas["ImportRowStatus"];
export type ImportOrigin = Schemas["ImportOrigin"];
export type ImportField = Schemas["ImportField"];
export type ImportOptions = Schemas["ImportOptions"];
export type ImportSource = Schemas["ImportSource"];
export type InstrumentMappingIn = Schemas["InstrumentMappingIn"];
export type InstrumentSuggestion = Schemas["InstrumentSuggestionOut"];
export type UnmappedInstrument = Schemas["UnmappedInstrumentOut"];

// Planner
export type Scenario = Schemas["ScenarioOut"];
export type ScenarioCreate = Schemas["ScenarioCreate"];
export type ScenarioUpdate = Schemas["ScenarioUpdate"];
export type ScenarioParams = Schemas["ScenarioParams"];
export type StreamIn = Schemas["StreamIn"];
export type StreamKind = Schemas["StreamKind"];
export type AnchorIn = Schemas["AnchorIn"];
export type AnchorKind = Schemas["AnchorKind"];
export type Frequency = Schemas["Frequency"];
export type PotWrapper = Schemas["PotWrapper"];
export type SpendingIn = Schemas["SpendingIn"];
export type SpendingMode = Schemas["SpendingMode"];
export type TaxFreeCash = Schemas["TaxFreeCash"];
export type GlidePathIn = Schemas["GlidePathIn"];
export type AllocationIn = Schemas["AllocationIn"];
export type MarketPreset = Schemas["MarketPreset"];
export type MarketPresetInfo = Schemas["MarketPresetOut"];
export type PlannerPot = Schemas["PotOut"];
export type SolveMode = Schemas["SolveMode"];
export type SolveQuality = Schemas["SolveQuality"];
export type SolveRequest = Schemas["SolveRequest"];
export type SolveResult = Schemas["SolveOut"];
export type FanPoint = Schemas["FanPointOut"];
export type IncomeRow = Schemas["IncomeRowOut"];

/** Header the API requires on state-changing cookie-authenticated requests (CSRF defence). */
export const CLIENT_HEADER = "X-Fireplan-Client";

export interface ApiClientOptions {
  /** API origin, e.g. "http://localhost:8000". Empty string = same origin (production). */
  baseUrl: string;
  /** Native clients (v2) pass a session token instead of relying on cookies. */
  bearerToken?: string;
}

export function createApiClient({ baseUrl, bearerToken }: ApiClientOptions) {
  const headers: Record<string, string> = { [CLIENT_HEADER]: "app" };
  if (bearerToken) headers.Authorization = `Bearer ${bearerToken}`;
  return createClient<paths>({ baseUrl, credentials: "include", headers });
}

export type ApiClient = ReturnType<typeof createApiClient>;

/** URL to navigate the browser to (not fetch) to start an OIDC login. */
export function loginUrl(baseUrl: string, providerId: string, next = "/"): string {
  return `${baseUrl}/api/auth/login/${encodeURIComponent(providerId)}?next=${encodeURIComponent(next)}`;
}
