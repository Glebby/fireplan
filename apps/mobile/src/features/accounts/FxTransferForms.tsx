import type { Account } from "@fireplan/api-client";
import { useState } from "react";
import { Text, View } from "react-native";

import { useAccounts, useCreateFx, useCreateTransfer, useInstruments } from "@/api/portfolio";
import { Button, DateField, Notice, SegmentedControl, Select, TextField } from "@/components";
import { parseIsoDate, todayIso } from "@/lib/dates";
import { parseDecimalInput } from "@/lib/money";

const CODE = /^[A-Z]{3}$/;

export function FxForm({ account, onDone }: { account: Account; onDone: () => void }) {
  const create = useCreateFx(account.id);
  const [date, setDate] = useState(todayIso());
  const [sellCurrency, setSellCurrency] = useState(account.currency);
  const [sellAmount, setSellAmount] = useState("");
  const [buyCurrency, setBuyCurrency] = useState(account.currency === "USD" ? "GBP" : "USD");
  const [buyAmount, setBuyAmount] = useState("");
  const [submitted, setSubmitted] = useState(false);

  const sell = parseDecimalInput(sellAmount);
  const buy = parseDecimalInput(buyAmount);
  const errors = {
    date: parseIsoDate(date) ? null : "Choose a date.",
    sell: sell && !sell.startsWith("-") ? null : "Enter the amount converted.",
    buy: buy && !buy.startsWith("-") ? null : "Enter the amount received.",
    currencies:
      !CODE.test(sellCurrency) || !CODE.test(buyCurrency)
        ? "Use 3-letter currency codes."
        : sellCurrency === buyCurrency
          ? "Choose two different currencies."
          : null,
  };

  const submit = () => {
    setSubmitted(true);
    if (Object.values(errors).some(Boolean) || !sell || !buy) return;
    create.mutate(
      {
        trade_date: date,
        sell_currency: sellCurrency,
        sell_amount: sell,
        buy_currency: buyCurrency,
        buy_amount: buy,
      },
      { onSuccess: onDone },
    );
  };

  return (
    <View className="gap-4">
      <Text className="text-base font-semibold text-slate-900">Currency conversion</Text>
      <DateField label="Date" value={date} onChange={setDate} max={todayIso()} error={submitted ? errors.date : null} />
      <View className="flex-row flex-wrap gap-4">
        <TextField label="Converted" value={sellAmount} onChangeText={setSellAmount} inputMode="decimal"
          error={submitted ? errors.sell : null} className="min-w-[160px] flex-1" />
        <TextField label="From" value={sellCurrency} onChangeText={(v) => setSellCurrency(v.toUpperCase())}
          maxLength={3} autoCapitalize="characters" className="w-24" />
      </View>
      <View className="flex-row flex-wrap gap-4">
        <TextField label="Received" value={buyAmount} onChangeText={setBuyAmount} inputMode="decimal"
          error={submitted ? errors.buy : null} className="min-w-[160px] flex-1" />
        <TextField label="To" value={buyCurrency} onChangeText={(v) => setBuyCurrency(v.toUpperCase())}
          maxLength={3} autoCapitalize="characters" className="w-24" />
      </View>
      {submitted && errors.currencies ? <Notice tone="error" message={errors.currencies} /> : null}
      {create.error ? <Notice tone="error" message={create.error.message} /> : null}
      <View className="flex-row gap-3">
        <Button title="Add conversion" onPress={submit} loading={create.isPending} />
        <Button title="Cancel" variant="secondary" onPress={onDone} disabled={create.isPending} />
      </View>
    </View>
  );
}

type TransferKind = "cash" | "units";

export function TransferForm({ account, onDone }: { account: Account; onDone: () => void }) {
  const accounts = useAccounts();
  const instruments = useInstruments();
  const create = useCreateTransfer(account.id);
  const [kind, setKind] = useState<TransferKind>("cash");
  const [date, setDate] = useState(todayIso());
  const [to, setTo] = useState("");
  const [amount, setAmount] = useState("");
  const [instrumentId, setInstrumentId] = useState("");
  const [quantity, setQuantity] = useState("");
  const [bookCost, setBookCost] = useState("");
  const [submitted, setSubmitted] = useState(false);

  const targets = (accounts.data ?? [])
    .filter((a) => a.id !== account.id && a.kind === "ledger")
    .map((a) => ({ value: a.id, label: a.name }));
  const a = parseDecimalInput(amount);
  const q = parseDecimalInput(quantity);
  const errors = {
    date: parseIsoDate(date) ? null : "Choose a date.",
    to: to ? null : "Choose the receiving account.",
    amount: kind === "cash" && (!a || a.startsWith("-")) ? "Enter a positive amount." : null,
    instrument: kind === "units" && !instrumentId ? "Choose an instrument." : null,
    quantity: kind === "units" && (!q || q.startsWith("-")) ? "Enter a positive number of units." : null,
    bookCost: bookCost.trim() && parseDecimalInput(bookCost) === null ? "Enter a valid amount." : null,
  };

  const submit = () => {
    setSubmitted(true);
    if (Object.values(errors).some(Boolean)) return;
    create.mutate(
      kind === "cash"
        ? { trade_date: date, to_account_id: to, amount: a, currency: account.currency }
        : {
            trade_date: date,
            to_account_id: to,
            instrument_id: instrumentId,
            quantity: q,
            book_cost: bookCost.trim() ? parseDecimalInput(bookCost) : null,
          },
      { onSuccess: onDone },
    );
  };

  return (
    <View className="gap-4">
      <Text className="text-base font-semibold text-slate-900">Transfer to another account</Text>
      <SegmentedControl
        options={[
          { value: "cash", label: "Cash" },
          { value: "units", label: "Holdings (in specie)" },
        ]}
        value={kind}
        onChange={setKind}
      />
      <View className="flex-row flex-wrap gap-4">
        <DateField label="Date" value={date} onChange={setDate} max={todayIso()}
          error={submitted ? errors.date : null} className="min-w-[180px] flex-1" />
        <Select label="To account" value={to} options={targets} onChange={setTo}
          error={submitted ? errors.to : null} className="min-w-[200px] flex-1" />
      </View>
      {kind === "cash" ? (
        <TextField label={`Amount (${account.currency})`} value={amount} onChangeText={setAmount}
          inputMode="decimal" error={submitted ? errors.amount : null} />
      ) : (
        <>
          <Select
            label="Instrument"
            value={instrumentId}
            options={(instruments.data ?? []).map((i) => ({ value: i.id, label: i.name }))}
            onChange={setInstrumentId}
            error={submitted ? errors.instrument : null}
          />
          <View className="flex-row flex-wrap gap-4">
            <TextField label="Units" value={quantity} onChangeText={setQuantity} inputMode="decimal"
              error={submitted ? errors.quantity : null} className="min-w-[140px] flex-1" />
            <TextField label={`Book cost moved (${account.currency}, optional)`} value={bookCost}
              onChangeText={setBookCost} inputMode="decimal" error={submitted ? errors.bookCost : null}
              className="min-w-[200px] flex-1" />
          </View>
        </>
      )}
      {create.error ? <Notice tone="error" message={create.error.message} /> : null}
      <View className="flex-row gap-3">
        <Button title="Add transfer" onPress={submit} loading={create.isPending} />
        <Button title="Cancel" variant="secondary" onPress={onDone} disabled={create.isPending} />
      </View>
    </View>
  );
}
