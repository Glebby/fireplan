import type { Account, AccountHoldings, Holding, Transaction, Valuation } from "@fireplan/api-client";
import { useState } from "react";
import { Text, View } from "react-native";

import {
  TX_PAGE_SIZE,
  useDeleteTransaction,
  useDeleteValuation,
  useHoldings,
  useInstruments,
  usePutValuation,
  useSetCashBalance,
  useTransactions,
  useValuations,
} from "@/api/portfolio";
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  DataTable,
  DateField,
  ErrorState,
  LoadingState,
  Notice,
  TextField,
} from "@/components";
import { formatDate, parseIsoDate, todayIso } from "@/lib/dates";
import { TX_TYPE_LABELS } from "@/lib/labels";
import {
  formatMoney,
  formatPrice,
  formatQuantity,
  isNegative,
  parseDecimalInput,
  subtractDecimal,
} from "@/lib/money";

import { FxForm, TransferForm } from "./FxTransferForms";
import { TransactionForm } from "./TransactionForm";

// --- holdings -----------------------------------------------------------------------------

export function HoldingsCard({ account }: { account: Account }) {
  const holdings = useHoldings(account.id);
  const instruments = useInstruments();
  const name = (id: string) => instruments.data?.find((i) => i.id === id)?.name ?? "…";

  if (holdings.isPending) return <Card title="Holdings"><LoadingState /></Card>;
  if (holdings.isError) {
    return (
      <Card title="Holdings">
        <ErrorState error={holdings.error} onRetry={() => void holdings.refetch()} />
      </Card>
    );
  }
  const data = holdings.data;
  const base = data.base_currency;
  return (
    <Card
      title="Holdings"
      description={`As of ${formatDate(data.as_of)}. Values in ${base}; book cost is the average cost.`}
    >
      <View className="gap-4">
        {data.missing.map((m) => (
          <Notice key={m} tone="warning" message={m} />
        ))}
        {data.holdings.some((h) => h.price_is_trade) ? (
          <Notice
            tone="warning"
            message="Some holdings have no market price yet, so they're valued at their last trade price. Prices are fetched by the evening refresh or Refresh now on the dashboard."
          />
        ) : null}
        <DataTable<Holding>
          rows={data.holdings}
          rowKey={(h) => h.instrument_id}
          empty="No holdings."
          columns={[
            { key: "name", title: "Instrument", render: (h) => name(h.instrument_id) },
            { key: "qty", title: "Units", width: 100, align: "right", render: (h) => formatQuantity(h.quantity) },
            {
              key: "price",
              title: "Price",
              width: 110,
              align: "right",
              render: (h) =>
                h.price ? (
                  h.price_is_trade && h.price_date ? (
                    <View className="items-end">
                      <Text className="text-sm text-slate-900">{formatPrice(h.price, h.currency)}</Text>
                      <Text className="text-xs text-amber-700">{`trade price, ${formatDate(h.price_date)}`}</Text>
                    </View>
                  ) : (
                    formatPrice(h.price, h.currency)
                  )
                ) : (
                  "—"
                ),
            },
            { key: "value", title: "Value", width: 120, align: "right", render: (h) => formatMoney(h.value_base, base) },
            { key: "cost", title: "Book cost", width: 120, align: "right", render: (h) => formatMoney(h.book_cost_base, base) },
            {
              key: "gain",
              title: "Gain",
              width: 110,
              align: "right",
              render: (h) => {
                if (!h.value_base) return "—";
                const gain = subtractDecimal(h.value_base, h.book_cost_base);
                return (
                  <Text className={isNegative(gain) ? "text-sm text-red-700" : "text-sm text-emerald-700"}>
                    {formatMoney(gain, base)}
                  </Text>
                );
              },
            },
          ]}
        />
        <CashSection account={account} holdings={data} />
        <Text className="text-base font-semibold text-slate-900">
          Total: {data.total_base ? formatMoney(data.total_base, base) : "incomplete (see above)"}
        </Text>
      </View>
    </Card>
  );
}

function CashSection({ account, holdings }: { account: Account; holdings: AccountHoldings }) {
  const [open, setOpen] = useState(false);
  const base = holdings.base_currency;
  const tracked = holdings.cash_tracked_from;

  return (
    <View className="gap-2">
      <View className="flex-row flex-wrap items-center justify-between gap-2">
        <Text className="text-sm font-medium text-slate-700">Cash</Text>
        {!open ? (
          <Button title="Set cash balance" size="sm" variant="secondary" onPress={() => setOpen(true)} />
        ) : null}
      </View>
      {tracked === null ? (
        <Notice
          message={
            "Cash isn't tracked for this account: it has no deposits, withdrawals or cash balance yet " +
            "(e.g. a broker export with trades only). Buys count as money paid in and sales as money " +
            "taken out, so the value is the holdings alone. If the account holds cash, set its balance."
          }
        />
      ) : (
        <>
          {holdings.cash.length ? (
            holdings.cash.map((c) => (
              <Text key={c.currency} className="text-sm text-slate-700">
                {formatMoney(c.amount, c.currency)}
                {c.currency !== base ? ` (${formatMoney(c.amount_base, base)})` : ""}
              </Text>
            ))
          ) : (
            <Text className="text-sm text-slate-700">{formatMoney("0", account.currency)}</Text>
          )}
          <Text className="text-xs text-slate-500">Tracked since {formatDate(tracked)}.</Text>
        </>
      )}
      {open ? <CashBalanceForm account={account} onDone={() => setOpen(false)} /> : null}
    </View>
  );
}

function CashBalanceForm({ account, onDone }: { account: Account; onDone: () => void }) {
  const set = useSetCashBalance(account.id);
  const [date, setDate] = useState(todayIso());
  const [balance, setBalance] = useState("");
  const [currency, setCurrency] = useState(account.currency);
  const [submitted, setSubmitted] = useState(false);
  const parsed = parseDecimalInput(balance);
  const errors = {
    date: parseIsoDate(date) ? null : "Choose a date.",
    balance: parsed === null ? "Enter the balance (0 if there's no cash)." : null,
    currency: /^[A-Z]{3}$/.test(currency) ? null : "Use a 3-letter code.",
  };

  const submit = () => {
    setSubmitted(true);
    if (Object.values(errors).some(Boolean) || parsed === null) return;
    set.mutate({ balance_date: date, balance: parsed, currency }, { onSuccess: onDone });
  };

  return (
    <View className="gap-4 rounded-lg border border-slate-200 bg-slate-50 p-4">
      <Text className="text-sm text-slate-600">
        The cash the broker shows at the end of the day. fireplan adds a cash adjustment for any
        difference. If the account has no cash tracking yet, it starts on this date.
      </Text>
      <View className="flex-row flex-wrap items-start gap-4">
        <DateField label="Date" value={date} onChange={setDate} max={todayIso()}
          error={submitted ? errors.date : null} className="min-w-[180px] flex-1" />
        <TextField label="Cash balance" value={balance} onChangeText={setBalance} inputMode="decimal"
          error={submitted ? errors.balance : null} className="min-w-[160px] flex-1" />
        <TextField label="Currency" value={currency} onChangeText={(v) => setCurrency(v.toUpperCase())}
          maxLength={3} autoCapitalize="characters" error={submitted ? errors.currency : null} className="w-24" />
      </View>
      {set.error ? <Notice tone="error" message={set.error.message} /> : null}
      <View className="flex-row gap-3">
        <Button title="Set balance" onPress={submit} loading={set.isPending} />
        <Button title="Cancel" variant="secondary" onPress={onDone} disabled={set.isPending} />
      </View>
    </View>
  );
}

// --- transactions -------------------------------------------------------------------------

type Editing = { mode: "add" } | { mode: "edit"; tx: Transaction } | { mode: "fx" } | { mode: "transfer" } | null;

export function TransactionsCard({ account }: { account: Account }) {
  const [page, setPage] = useState(0);
  const transactions = useTransactions(account.id, page);
  const instruments = useInstruments();
  const remove = useDeleteTransaction();
  const [editing, setEditing] = useState<Editing>(null);
  const [deleting, setDeleting] = useState<Transaction | null>(null);
  const name = (id: string | null) => (id ? (instruments.data?.find((i) => i.id === id)?.name ?? "…") : "");
  const total = transactions.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / TX_PAGE_SIZE));
  const done = () => setEditing(null);

  return (
    <Card
      title="Transactions"
      description="Amounts are signed: money in is positive, money out negative."
      action={
        editing === null ? (
          <View className="flex-row flex-wrap justify-end gap-2">
            <Button title="Add" size="sm" onPress={() => setEditing({ mode: "add" })} />
            <Button title="Convert currency" size="sm" variant="secondary" onPress={() => setEditing({ mode: "fx" })} />
            <Button title="Transfer" size="sm" variant="secondary" onPress={() => setEditing({ mode: "transfer" })} />
          </View>
        ) : null
      }
    >
      {editing ? (
        <View className="mb-4 rounded-lg border border-slate-200 bg-slate-50 p-4">
          {editing.mode === "fx" ? (
            <FxForm account={account} onDone={done} />
          ) : editing.mode === "transfer" ? (
            <TransferForm account={account} onDone={done} />
          ) : (
            <TransactionForm
              key={editing.mode === "edit" ? editing.tx.id : "new"}
              account={account}
              transaction={editing.mode === "edit" ? editing.tx : undefined}
              onDone={done}
            />
          )}
        </View>
      ) : null}
      {transactions.isPending ? (
        <LoadingState />
      ) : transactions.isError ? (
        <ErrorState error={transactions.error} onRetry={() => void transactions.refetch()} />
      ) : (
        <View className="gap-3">
          <DataTable<Transaction>
            rows={transactions.data.items}
            rowKey={(t) => t.id}
            minWidth={760}
            empty="No transactions yet. Add an opening position or import a CSV."
            columns={[
              { key: "date", title: "Date", width: 110, render: (t) => formatDate(t.trade_date) },
              {
                key: "type",
                title: "Type",
                width: 150,
                render: (t) => (
                  <View className="flex-row flex-wrap items-center gap-1">
                    <Text className="text-sm text-slate-800">{TX_TYPE_LABELS[t.type]}</Text>
                    {t.import_batch_id ? <Badge label="Imported" /> : null}
                  </View>
                ),
              },
              { key: "inst", title: "Instrument / note", render: (t) => name(t.instrument_id) || t.description || "" },
              { key: "qty", title: "Units", width: 90, align: "right", render: (t) => (t.quantity ? formatQuantity(t.quantity) : "") },
              { key: "amount", title: "Amount", width: 120, align: "right", render: (t) => (t.amount !== "0" ? formatMoney(t.amount, t.currency) : "") },
              {
                key: "actions",
                title: "",
                width: 130,
                align: "right",
                render: (t) => (
                  <View className="flex-row gap-1">
                    {!t.link_id && t.type !== "fx" && t.type !== "cash_adjustment" ? (
                      <Button title="Edit" size="sm" variant="ghost" onPress={() => setEditing({ mode: "edit", tx: t })} />
                    ) : null}
                    <Button
                      title="Delete"
                      size="sm"
                      variant="ghost"
                      onPress={() => {
                        remove.reset();
                        setDeleting(t);
                      }}
                    />
                  </View>
                ),
              },
            ]}
          />
          {pages > 1 ? (
            <View className="flex-row items-center gap-3">
              <Button title="Newer" size="sm" variant="secondary" disabled={page === 0} onPress={() => setPage(page - 1)} />
              <Text className="text-sm text-slate-600">
                Page {page + 1} of {pages} ({total} transactions)
              </Text>
              <Button title="Older" size="sm" variant="secondary" disabled={page + 1 >= pages} onPress={() => setPage(page + 1)} />
            </View>
          ) : null}
        </View>
      )}
      <ConfirmDialog
        visible={deleting !== null}
        title="Delete this transaction?"
        message={
          deleting?.link_id
            ? "This is one leg of a currency conversion or transfer; both legs will be deleted."
            : "This can't be undone."
        }
        confirmLabel="Delete"
        destructive
        loading={remove.isPending}
        error={remove.error}
        onCancel={() => setDeleting(null)}
        onConfirm={() => deleting && remove.mutate(deleting.id, { onSuccess: () => setDeleting(null) })}
      />
    </Card>
  );
}

// --- manual valuations --------------------------------------------------------------------

export function ValuationsCard({ account }: { account: Account }) {
  const valuations = useValuations(account.id);
  const put = usePutValuation(account.id);
  const remove = useDeleteValuation();
  const [date, setDate] = useState(todayIso());
  const [value, setValue] = useState("");
  const [note, setNote] = useState("");
  const [submitted, setSubmitted] = useState(false);

  const parsed = parseDecimalInput(value);
  const errors = {
    date: parseIsoDate(date) ? null : "Choose a date.",
    value: parsed === null || parsed.startsWith("-") ? "Enter the value." : null,
  };

  const submit = () => {
    setSubmitted(true);
    if (errors.date || errors.value || parsed === null) return;
    put.mutate(
      { valuation_date: date, value: parsed, note: note.trim() || null },
      {
        onSuccess: () => {
          setValue("");
          setNote("");
          setSubmitted(false);
        },
      },
    );
  };

  return (
    <Card
      title="Valuations"
      description="The account's value on each date; it stays at the latest value until the next one."
    >
      <View className="gap-4">
        <View className="flex-row flex-wrap items-start gap-4">
          <DateField label="Date" value={date} onChange={setDate} max={todayIso()}
            error={submitted ? errors.date : null} className="min-w-[180px] flex-1" />
          <TextField label={`Value (${account.currency})`} value={value} onChangeText={setValue}
            inputMode="decimal" error={submitted ? errors.value : null} className="min-w-[160px] flex-1" />
          <TextField label="Note (optional)" value={note} onChangeText={setNote} maxLength={300}
            className="min-w-[200px] flex-1" />
        </View>
        {put.error ? <Notice tone="error" message={put.error.message} /> : null}
        <Button title="Save valuation" onPress={submit} loading={put.isPending} className="self-start" />
        {valuations.isPending ? (
          <LoadingState />
        ) : valuations.isError ? (
          <ErrorState error={valuations.error} onRetry={() => void valuations.refetch()} />
        ) : (
          <DataTable<Valuation>
            rows={valuations.data}
            rowKey={(v) => v.id}
            minWidth={480}
            empty="No valuations yet."
            columns={[
              { key: "date", title: "Date", width: 120, render: (v) => formatDate(v.valuation_date) },
              { key: "value", title: "Value", width: 140, align: "right", render: (v) => formatMoney(v.value, account.currency) },
              { key: "note", title: "Note", render: (v) => v.note ?? "" },
              {
                key: "actions",
                title: "",
                width: 90,
                align: "right",
                render: (v) => (
                  <Button title="Delete" size="sm" variant="ghost" loading={remove.isPending && remove.variables === v.id}
                    onPress={() => remove.mutate(v.id)} />
                ),
              },
            ]}
          />
        )}
      </View>
    </Card>
  );
}
