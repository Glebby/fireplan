import type {
  AccountCreate,
  AccountUpdate,
  ApplySplitIn,
  CashBalanceIn,
  ConversionIn,
  FxConversionIn,
  ImportOptions,
  InstrumentCreate,
  InstrumentMappingIn,
  InstrumentUpdate,
  MergeInstrumentIn,
  ProviderCreate,
  ProviderCredentialsIn,
  ProviderUpdate,
  TransactionIn,
  TransferIn,
} from "@fireplan/api-client";
import { keepPreviousData, useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { api } from "./client";
import { unwrap } from "./errors";

/** Everything derived from the ledger lives under "ledger" so one invalidation refreshes it. */
export const portfolioKeys = {
  accounts: ["accounts"] as const,
  tags: ["tags"] as const,
  providers: ["providers"] as const,
  builtinProviders: ["providers", "builtin"] as const,
  instruments: ["instruments"] as const,
  catalogue: (q: string) => ["catalogue", q] as const,
  lookup: (q: string) => ["instrument-lookup", q] as const,
  prices: (instrumentId: string) => ["prices", instrumentId] as const,
  ledger: ["ledger"] as const,
  transactions: (accountId: string, page: number) => ["ledger", "transactions", accountId, page] as const,
  holdings: (accountId: string) => ["ledger", "holdings", accountId] as const,
  valuations: (accountId: string) => ["ledger", "valuations", accountId] as const,
  summary: ["ledger", "summary"] as const,
  series: (accountIds: string[], start?: string) =>
    ["ledger", "series", accountIds.join(","), start ?? ""] as const,
  returns: (accountIds: string[]) => ["ledger", "returns", accountIds.join(",")] as const,
  allocation: (accountIds: string[], includeProperty: boolean) =>
    ["ledger", "allocation", accountIds.join(","), includeProperty] as const,
  mergedHoldings: (accountIds: string[]) => ["ledger", "merged-holdings", accountIds.join(",")] as const,
  income: (accountIds: string[]) => ["ledger", "income", accountIds.join(",")] as const,
  jobRuns: ["jobs", "runs"] as const,
  imports: ["imports"] as const,
  importPreview: (id: string) => ["imports", id] as const,
};

function invalidateLedger(queryClient: QueryClient) {
  void queryClient.invalidateQueries({ queryKey: portfolioKeys.ledger });
  void queryClient.invalidateQueries({ queryKey: portfolioKeys.jobRuns });
}

/** After an account changes: the accounts, the providers' account counts and the ledger. */
function invalidateAccounts(queryClient: QueryClient) {
  void queryClient.invalidateQueries({ queryKey: portfolioKeys.accounts });
  void queryClient.invalidateQueries({ queryKey: portfolioKeys.providers, exact: true });
  invalidateLedger(queryClient);
}

// --- accounts & tags ----------------------------------------------------------------------

export function useAccounts() {
  return useQuery({
    queryKey: portfolioKeys.accounts,
    queryFn: () => unwrap(api.GET("/api/accounts")),
  });
}

export function useCreateAccount() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: AccountCreate) => unwrap(api.POST("/api/accounts", { body })),
    onSuccess: () => {
      invalidateAccounts(queryClient);
    },
  });
}

export function useUpdateAccount() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: AccountUpdate & { id: string }) =>
      unwrap(api.PATCH("/api/accounts/{account_id}", { params: { path: { account_id: id } }, body })),
    onSuccess: () => {
      invalidateAccounts(queryClient);
    },
  });
}

export function useDeleteAccount() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/api/accounts/{account_id}", { params: { path: { account_id: id } } })),
    onSuccess: () => {
      invalidateAccounts(queryClient);
      void queryClient.invalidateQueries({ queryKey: portfolioKeys.imports });
    },
  });
}

export function useTags() {
  return useQuery({ queryKey: portfolioKeys.tags, queryFn: () => unwrap(api.GET("/api/tags")) });
}

export function useCreateTag() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (name: string) => unwrap(api.POST("/api/tags", { body: { name } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: portfolioKeys.tags }),
  });
}

export function useDeleteTag() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => unwrap(api.DELETE("/api/tags/{tag_id}", { params: { path: { tag_id: id } } })),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: portfolioKeys.tags });
      void queryClient.invalidateQueries({ queryKey: portfolioKeys.accounts });
    },
  });
}

// --- providers ----------------------------------------------------------------------------

/** The household's providers (brokers, platforms, banks). Not the sign-in providers. */
export function useAccountProviders() {
  return useQuery({ queryKey: portfolioKeys.providers, queryFn: () => unwrap(api.GET("/api/providers")) });
}

/** The brokers fireplan has integrations for; picking one creates the household's provider. */
export function useBuiltinProviders() {
  return useQuery({
    queryKey: portfolioKeys.builtinProviders,
    queryFn: () => unwrap(api.GET("/api/providers/builtin")),
    staleTime: Infinity,
  });
}

export function useCreateProvider() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ProviderCreate) => unwrap(api.POST("/api/providers", { body })),
    // Also after a failure: a 409 means someone else just added that name, and the refreshed
    // list lets the picker select it.
    onSettled: () => queryClient.invalidateQueries({ queryKey: portfolioKeys.providers, exact: true }),
  });
}

export function useUpdateProvider() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: ProviderUpdate & { id: string }) =>
      unwrap(api.PATCH("/api/providers/{provider_id}", { params: { path: { provider_id: id } }, body })),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: portfolioKeys.providers, exact: true });
      void queryClient.invalidateQueries({ queryKey: portfolioKeys.accounts });
    },
  });
}

export function useDeleteProvider() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/api/providers/{provider_id}", { params: { path: { provider_id: id } } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: portfolioKeys.providers, exact: true }),
  });
}

export function useSetProviderCredentials() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: ProviderCredentialsIn & { id: string }) =>
      unwrap(api.PUT("/api/providers/{provider_id}/credentials", { params: { path: { provider_id: id } }, body })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: portfolioKeys.providers, exact: true }),
  });
}

export function useClearProviderCredentials() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/api/providers/{provider_id}/credentials", { params: { path: { provider_id: id } } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: portfolioKeys.providers, exact: true }),
  });
}

export function useTestProviderCredentials() {
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.POST("/api/providers/{provider_id}/credentials/test", { params: { path: { provider_id: id } } })),
  });
}

/** Pending re-fetches after "Sync now", per provider: a second click restarts them. */
const syncRefetches = new Map<string, ReturnType<typeof setTimeout>[]>();

export function useSyncProvider() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.POST("/api/providers/{provider_id}/sync", { params: { path: { provider_id: id } } })),
    onSuccess: (_data, id) => {
      syncRefetches.get(id)?.forEach(clearTimeout);
      // IBKR takes seconds to minutes to generate a statement: look again for a few minutes.
      const timers = [3000, 15000, 45000, 90000, 180000, 240000].map((delay) =>
        setTimeout(() => {
          invalidateLedger(queryClient);
          void queryClient.invalidateQueries({ queryKey: portfolioKeys.imports });
        }, delay),
      );
      syncRefetches.set(id, timers);
    },
  });
}

// --- instruments --------------------------------------------------------------------------

export function useInstruments() {
  return useQuery({
    queryKey: portfolioKeys.instruments,
    queryFn: () => unwrap(api.GET("/api/instruments")),
  });
}

export function useCatalogue(q: string) {
  return useQuery({
    queryKey: portfolioKeys.catalogue(q),
    queryFn: () => unwrap(api.GET("/api/catalogue/instruments", { params: { query: { q: q || null } } })),
    staleTime: Infinity,
    placeholderData: keepPreviousData,
  });
}

/** Online search (Yahoo, or EODHD if configured). Runs only for a submitted, non-empty query:
 * each new query is sent to the provider (the server caches results for 30 days). */
export function useInstrumentLookup(q: string) {
  return useQuery({
    queryKey: portfolioKeys.lookup(q),
    queryFn: () => unwrap(api.GET("/api/instruments/lookup", { params: { query: { q } } })),
    enabled: q.length >= 2,
    staleTime: Infinity,
    retry: false,
  });
}

export function useCreateInstrument() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: InstrumentCreate) => unwrap(api.POST("/api/instruments", { body })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: portfolioKeys.instruments }),
  });
}

export function useUpdateInstrument() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: InstrumentUpdate & { id: string }) =>
      unwrap(
        api.PATCH("/api/instruments/{instrument_id}", { params: { path: { instrument_id: id } }, body }),
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: portfolioKeys.instruments });
      invalidateLedger(queryClient);
    },
  });
}

export function useDeleteInstrument() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/api/instruments/{instrument_id}", { params: { path: { instrument_id: id } } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: portfolioKeys.instruments }),
  });
}

export function usePrices(instrumentId: string) {
  return useQuery({
    queryKey: portfolioKeys.prices(instrumentId),
    queryFn: () =>
      unwrap(
        api.GET("/api/instruments/{instrument_id}/prices", {
          params: { path: { instrument_id: instrumentId }, query: { limit: 30 } },
        }),
      ),
  });
}

export function usePutPrice(instrumentId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { price_date: string; close: string }) =>
      unwrap(
        api.PUT("/api/instruments/{instrument_id}/prices", {
          params: { path: { instrument_id: instrumentId } },
          body,
        }),
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: portfolioKeys.prices(instrumentId) });
      invalidateLedger(queryClient);
    },
  });
}

export function useDeletePrice(instrumentId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (priceDate: string) =>
      unwrap(
        api.DELETE("/api/instruments/{instrument_id}/prices/{price_date}", {
          params: { path: { instrument_id: instrumentId, price_date: priceDate } },
        }),
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: portfolioKeys.prices(instrumentId) });
      invalidateLedger(queryClient);
    },
  });
}

// --- corporate actions --------------------------------------------------------------------

export function useApplySplit() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ApplySplitIn) => unwrap(api.POST("/api/instruments/apply-split", { body })),
    onSuccess: () => invalidateLedger(queryClient),
  });
}

export function useMergePreview(sourceId: string, targetId: string) {
  return useQuery({
    queryKey: ["merge-preview", sourceId, targetId] as const,
    queryFn: () =>
      unwrap(
        api.GET("/api/instruments/{instrument_id}/merge-preview", {
          params: { path: { instrument_id: sourceId }, query: { target_instrument_id: targetId } },
        }),
      ),
    enabled: !!sourceId && !!targetId && sourceId !== targetId,
  });
}

export function useMergeInstrument(sourceId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: MergeInstrumentIn) =>
      unwrap(
        api.POST("/api/instruments/{instrument_id}/merge", {
          params: { path: { instrument_id: sourceId } },
          body,
        }),
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: portfolioKeys.instruments });
      invalidateLedger(queryClient);
    },
  });
}

export function useConvertInstrument() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ConversionIn) => unwrap(api.POST("/api/instruments/convert", { body })),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: portfolioKeys.instruments });
      invalidateLedger(queryClient);
    },
  });
}

// --- ledger -------------------------------------------------------------------------------

export const TX_PAGE_SIZE = 50;

export function useTransactions(accountId: string, page: number) {
  return useQuery({
    queryKey: portfolioKeys.transactions(accountId, page),
    queryFn: () =>
      unwrap(
        api.GET("/api/accounts/{account_id}/transactions", {
          params: {
            path: { account_id: accountId },
            query: { limit: TX_PAGE_SIZE, offset: page * TX_PAGE_SIZE },
          },
        }),
      ),
    placeholderData: keepPreviousData,
  });
}

export function useHoldings(accountId: string) {
  return useQuery({
    queryKey: portfolioKeys.holdings(accountId),
    queryFn: () =>
      unwrap(api.GET("/api/accounts/{account_id}/holdings", { params: { path: { account_id: accountId } } })),
  });
}

export function useCreateTransaction(accountId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: TransactionIn) =>
      unwrap(
        api.POST("/api/accounts/{account_id}/transactions", {
          params: { path: { account_id: accountId } },
          body,
        }),
      ),
    onSuccess: () => invalidateLedger(queryClient),
  });
}

export function useUpdateTransaction() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: TransactionIn & { id: string }) =>
      unwrap(api.PUT("/api/transactions/{transaction_id}", { params: { path: { transaction_id: id } }, body })),
    onSuccess: () => invalidateLedger(queryClient),
  });
}

export function useDeleteTransaction() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/api/transactions/{transaction_id}", { params: { path: { transaction_id: id } } })),
    onSuccess: () => invalidateLedger(queryClient),
  });
}

export function useCreateFx(accountId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: FxConversionIn) =>
      unwrap(api.POST("/api/accounts/{account_id}/fx", { params: { path: { account_id: accountId } }, body })),
    onSuccess: () => invalidateLedger(queryClient),
  });
}

export function useCreateTransfer(accountId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: TransferIn) =>
      unwrap(
        api.POST("/api/accounts/{account_id}/transfers", { params: { path: { account_id: accountId } }, body }),
      ),
    onSuccess: () => invalidateLedger(queryClient),
  });
}

export function useSetCashBalance(accountId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CashBalanceIn) =>
      unwrap(
        api.POST("/api/accounts/{account_id}/cash-balance", { params: { path: { account_id: accountId } }, body }),
      ),
    onSuccess: () => invalidateLedger(queryClient),
  });
}

export function useValuations(accountId: string) {
  return useQuery({
    queryKey: portfolioKeys.valuations(accountId),
    queryFn: () =>
      unwrap(api.GET("/api/accounts/{account_id}/valuations", { params: { path: { account_id: accountId } } })),
  });
}

export function usePutValuation(accountId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { valuation_date: string; value: string; note?: string | null }) =>
      unwrap(
        api.PUT("/api/accounts/{account_id}/valuations", { params: { path: { account_id: accountId } }, body }),
      ),
    onSuccess: () => invalidateLedger(queryClient),
  });
}

export function useDeleteValuation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/api/valuations/{valuation_id}", { params: { path: { valuation_id: id } } })),
    onSuccess: () => invalidateLedger(queryClient),
  });
}

export function usePortfolioSummary() {
  return useQuery({
    queryKey: portfolioKeys.summary,
    queryFn: () => unwrap(api.GET("/api/portfolio/summary")),
  });
}

/**
 * Daily value and net contributions. `accountIds` undefined = all accounts; an empty list
 * matches nothing, so the request is skipped.
 */
export function usePortfolioSeries(accountIds?: string[], start?: string) {
  return useQuery({
    queryKey: portfolioKeys.series(accountIds ?? ["all"], start),
    queryFn: () =>
      unwrap(
        api.GET("/api/portfolio/series", {
          params: { query: { ...(accountIds ? { account_id: accountIds } : {}), ...(start ? { start } : {}) } },
        }),
      ),
    enabled: accountIds === undefined || accountIds.length > 0,
    placeholderData: keepPreviousData,
  });
}

/** Returns over the standard periods; same `accountIds` convention as usePortfolioSeries. */
export function usePortfolioReturns(accountIds?: string[]) {
  return useQuery({
    queryKey: portfolioKeys.returns(accountIds ?? ["all"]),
    queryFn: () =>
      unwrap(
        api.GET("/api/portfolio/returns", {
          params: { query: accountIds ? { account_id: accountIds } : {} },
        }),
      ),
    enabled: accountIds === undefined || accountIds.length > 0,
    placeholderData: keepPreviousData,
  });
}

/** Today's breakdowns; same `accountIds` convention as usePortfolioSeries. */
export function usePortfolioAllocation(accountIds: string[] | undefined, includeProperty: boolean) {
  return useQuery({
    queryKey: portfolioKeys.allocation(accountIds ?? ["all"], includeProperty),
    queryFn: () =>
      unwrap(
        api.GET("/api/portfolio/allocation", {
          params: {
            query: { ...(accountIds ? { account_id: accountIds } : {}), include_property: includeProperty },
          },
        }),
      ),
    enabled: accountIds === undefined || accountIds.length > 0,
    placeholderData: keepPreviousData,
  });
}

/** Holdings merged across the selected accounts; same `accountIds` convention. */
export function useMergedHoldings(accountIds: string[] | undefined) {
  return useQuery({
    queryKey: portfolioKeys.mergedHoldings(accountIds ?? ["all"]),
    queryFn: () =>
      unwrap(
        api.GET("/api/portfolio/holdings", {
          params: { query: accountIds ? { account_id: accountIds } : {} },
        }),
      ),
    enabled: accountIds === undefined || accountIds.length > 0,
    placeholderData: keepPreviousData,
  });
}

/** Dividends and interest by month; same `accountIds` convention as usePortfolioSeries. */
export function usePortfolioIncome(accountIds: string[] | undefined) {
  return useQuery({
    queryKey: portfolioKeys.income(accountIds ?? ["all"]),
    queryFn: () =>
      unwrap(
        api.GET("/api/portfolio/income", {
          params: { query: accountIds ? { account_id: accountIds } : {} },
        }),
      ),
    enabled: accountIds === undefined || accountIds.length > 0,
    placeholderData: keepPreviousData,
  });
}

// --- jobs ---------------------------------------------------------------------------------

export function useJobRuns() {
  return useQuery({
    queryKey: portfolioKeys.jobRuns,
    queryFn: () => unwrap(api.GET("/api/jobs/runs", { params: { query: { limit: 15 } } })),
    // Poll while something is running.
    refetchInterval: (query) =>
      query.state.data?.some((r) => r.status === "running") ? 3000 : false,
  });
}

export function useRefreshNow() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => unwrap(api.POST("/api/jobs/refresh")),
    onSuccess: () => {
      // The worker picks the job up within seconds; poll the run list for a little while.
      for (const delay of [2000, 6000, 15000, 30000]) {
        setTimeout(() => invalidateLedger(queryClient), delay);
      }
    },
  });
}

// --- imports ------------------------------------------------------------------------------

export function useImports() {
  return useQuery({ queryKey: portfolioKeys.imports, queryFn: () => unwrap(api.GET("/api/imports")) });
}

export function useImportPreview(id: string) {
  return useQuery({
    queryKey: portfolioKeys.importPreview(id),
    queryFn: () => unwrap(api.GET("/api/imports/{batch_id}", { params: { path: { batch_id: id } } })),
  });
}

export interface UploadFile {
  name: string;
  blob: Blob;
}

/** Form data with each file under the repeated `file` field. */
function filesForm(files: UploadFile[], fields: Record<string, string> = {}): FormData {
  const form = new FormData();
  for (const [key, value] of Object.entries(fields)) form.append(key, value);
  for (const f of files) form.append("file", f.blob, f.name);
  return form;
}

export function useUploadImport() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ accountId, files }: { accountId: string; files: UploadFile[] }) =>
      unwrap(
        api.POST("/api/imports", {
          // The generated type says `string` for binary fields; FormData carries the Blobs.
          body: { account_id: accountId, file: [] },
          bodySerializer: () => filesForm(files, { account_id: accountId }),
        }),
      ),
    onSuccess: (preview) => {
      queryClient.setQueryData(portfolioKeys.importPreview(preview.batch.id), preview);
      void queryClient.invalidateQueries({ queryKey: portfolioKeys.imports, exact: true });
      // An IBKR statement may have saved the account's broker account ID.
      void queryClient.invalidateQueries({ queryKey: portfolioKeys.accounts });
    },
  });
}

function useImportMutation<Vars, Data>(
  id: string,
  request: (vars: Vars) => Promise<Data>,
  { ledger = false }: { ledger?: boolean } = {},
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: request,
    onSuccess: (data) => {
      if (data && typeof data === "object" && "rows" in data) {
        queryClient.setQueryData(portfolioKeys.importPreview(id), data);
      } else {
        void queryClient.invalidateQueries({ queryKey: portfolioKeys.importPreview(id) });
      }
      void queryClient.invalidateQueries({ queryKey: portfolioKeys.imports, exact: true });
      if (ledger) invalidateLedger(queryClient);
    },
  });
}

export function useAddImportFiles(id: string) {
  return useImportMutation(id, (files: UploadFile[]) =>
    unwrap(
      api.POST("/api/imports/{batch_id}/files", {
        params: { path: { batch_id: id } },
        body: { file: [] },
        bodySerializer: () => filesForm(files),
      }),
    ),
  );
}

export function useRemoveImportFile(id: string) {
  return useImportMutation(id, (fileId: string) =>
    unwrap(
      api.DELETE("/api/imports/{batch_id}/files/{file_id}", {
        params: { path: { batch_id: id, file_id: fileId } },
      }),
    ),
  );
}

export function useImportOptions(id: string) {
  const queryClient = useQueryClient();
  return useImportMutation(id, async (body: ImportOptions) => {
    const preview = await unwrap(
      api.PUT("/api/imports/{batch_id}/options", { params: { path: { batch_id: id } }, body }),
    );
    // Re-staging as an IBKR statement may save the account's broker account ID.
    void queryClient.invalidateQueries({ queryKey: portfolioKeys.accounts });
    return preview;
  });
}

export function useMapImportInstrument(id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: InstrumentMappingIn) =>
      unwrap(api.POST("/api/imports/{batch_id}/mappings", { params: { path: { batch_id: id } }, body })),
    onSuccess: (preview) => {
      queryClient.setQueryData(portfolioKeys.importPreview(id), preview);
      // The mapping is stored as an instrument symbol.
      void queryClient.invalidateQueries({ queryKey: portfolioKeys.instruments });
    },
  });
}

export function useCreateImportInstruments(id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    /** `keys` omitted: the unmapped keys with `create_default`. */
    mutationFn: (keys?: string[]) =>
      unwrap(
        api.POST("/api/imports/{batch_id}/instruments", {
          params: { path: { batch_id: id } },
          body: { keys: keys ?? null },
        }),
      ),
    onSuccess: (preview) => {
      queryClient.setQueryData(portfolioKeys.importPreview(id), preview);
      void queryClient.invalidateQueries({ queryKey: portfolioKeys.instruments });
    },
  });
}

export function useCommitImport(id: string) {
  return useImportMutation(
    id,
    ({ skipInvalid, skipHeld = false }: { skipInvalid: boolean; skipHeld?: boolean }) =>
      unwrap(
        api.POST("/api/imports/{batch_id}/commit", {
          params: { path: { batch_id: id } },
          body: { skip_invalid: skipInvalid, skip_held: skipHeld },
        }),
      ),
    { ledger: true },
  );
}

export function useUndoImport(id: string) {
  return useImportMutation(
    id,
    () => unwrap(api.POST("/api/imports/{batch_id}/undo", { params: { path: { batch_id: id } } })),
    { ledger: true },
  );
}

export function useDiscardImport() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/api/imports/{batch_id}", { params: { path: { batch_id: id } } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: portfolioKeys.imports, exact: true }),
  });
}
