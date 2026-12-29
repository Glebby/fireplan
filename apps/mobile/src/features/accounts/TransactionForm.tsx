import type { Account, Transaction, TransactionIn, TransactionType } from "@fireplan/api-client";
import { useState } from "react";
import { Text, View } from "react-native";

import { useCreateTransaction, useInstruments, useUpdateTransaction } from "@/api/portfolio";
import { Button, DateField, Notice, Select, TextField } from "@/components";
import { todayIso, parseIsoDate } from "@/lib/dates";
import { TX_TYPE_LABELS } from "@/lib/labels";
import { negate, parseDecimalInput } from "@/lib/money";

type Need = "required" | "optional" | "none";

interface TypeSpec {
  instrument: Need;
  /** Sign applied to the unsigned quantity / amount the user types (0 = typed as signed). */
  quantitySign: 1 | -1 | 0;
  amountSign: 1 | -1;
  amountLabel: string;
  quantityLabel?: string;
  bookCost?: boolean;
  price?: boolean;
}

// Currency conversions, cash adjustments and instrument conversions have their own
// forms / are auto-created.
type FormType = Exclude<TransactionType, "fx" | "cash_adjustment" | "conversion_out" | "conversion_in">;

const SPECS: Record<FormType, TypeSpec> = {
  buy: { instrument: "required", quantitySign: 1, amountSign: -1, amountLabel: "Total cost, including fees", price: true },
  sell: { instrument: "required", quantitySign: -1, amountSign: 1, amountLabel: "Proceeds, after fees", price: true },
  dividend: { instrument: "optional", quantitySign: 1, amountSign: 1, amountLabel: "Amount received" },
  interest: { instrument: "none", quantitySign: 1, amountSign: 1, amountLabel: "Amount received" },
  fee: { instrument: "optional", quantitySign: 1, amountSign: -1, amountLabel: "Amount charged" },
  deposit: { instrument: "none", quantitySign: 1, amountSign: 1, amountLabel: "Amount paid in" },
  withdrawal: { instrument: "none", quantitySign: 1, amountSign: -1, amountLabel: "Amount taken out" },
  opening_position: {
    instrument: "optional", quantitySign: 1, amountSign: 1, amountLabel: "Cash balance",
    bookCost: true, price: true,
  },
  transfer_in: { instrument: "optional", quantitySign: 1, amountSign: 1, amountLabel: "Cash received", bookCost: true },
  transfer_out: { instrument: "optional", quantitySign: -1, amountSign: -1, amountLabel: "Cash sent" },
  split: {
    instrument: "required", quantitySign: 0, amountSign: 1, amountLabel: "",
    quantityLabel: "Units added (negative for a consolidation)",
  },
};

const UNIT_OR_CASH_TYPES: FormType[] = ["opening_position", "transfer_in", "transfer_out"];

const TYPE_OPTIONS = (Object.keys(SPECS) as FormType[]).map((value) => ({
  value,
  label: TX_TYPE_LABELS[value],
}));

function unsigned(value: string | null | undefined): string {
  if (!value) return "";
  return value.startsWith("-") ? value.slice(1) : value;
}

export interface TransactionFormProps {
  account: Account;
  transaction?: Transaction;
  onDone: () => void;
}

export function TransactionForm({ account, transaction, onDone }: TransactionFormProps) {
  const instruments = useInstruments();
  const create = useCreateTransaction(account.id);
  const update = useUpdateTransaction();
  const mutation = transaction ? update : create;

  const [type, setType] = useState<FormType>(
    transaction && transaction.type in SPECS ? (transaction.type as FormType) : "buy",
  );
  const [date, setDate] = useState(transaction?.trade_date ?? todayIso());
  const [instrumentId, setInstrumentId] = useState(transaction?.instrument_id ?? "");
  const [quantity, setQuantity] = useState(
    transaction?.type === "split" ? (transaction.quantity ?? "") : unsigned(transaction?.quantity),
  );
  const [price, setPrice] = useState(transaction?.price ?? "");
  const [amount, setAmount] = useState(unsigned(transaction?.amount));
  const [currency, setCurrency] = useState(transaction?.currency ?? account.currency);
  const [bookCost, setBookCost] = useState(transaction?.book_cost ?? "");
  const [description, setDescription] = useState(transaction?.description ?? "");
  const [submitted, setSubmitted] = useState(false);

  const spec = SPECS[type];
  // Transfers and opening positions are of units when an instrument is chosen, else of cash.
  const unitOrCash = UNIT_OR_CASH_TYPES.includes(type);
  const units = spec.instrument === "required" || (unitOrCash && Boolean(instrumentId));
  const showAmount = type !== "split" && !(units && unitOrCash);
  const instrument = instruments.data?.find((i) => i.id === instrumentId);

  const q = units ? parseDecimalInput(quantity) : null;
  const a = showAmount ? parseDecimalInput(amount) : "0";
  const errors = {
    date: parseIsoDate(date) ? null : "Choose a date.",
    instrument: spec.instrument === "required" && !instrumentId ? "Choose an instrument." : null,
    quantity: units && q === null ? "Enter a number of units." : null,
    amount: showAmount && a === null ? "Enter an amount." : null,
    price: price.trim() && parseDecimalInput(price) === null ? "Enter a valid price." : null,
    bookCost: bookCost.trim() && parseDecimalInput(bookCost) === null ? "Enter a valid amount." : null,
    currency: /^[A-Z]{3}$/.test(currency) ? null : "Use a 3-letter code.",
  };

  const submit = () => {
    setSubmitted(true);
    if (Object.values(errors).some(Boolean)) return;
    const bare = q?.replace(/^-/, "") ?? null;
    const signedQuantity =
      !units || q === null || bare === null
        ? null
        : spec.quantitySign === 0
          ? q
          : spec.quantitySign === -1
            ? negate(bare)
            : bare;
    const rawAmount = (a ?? "0").replace(/^-/, "");
    const body: TransactionIn = {
      type,
      trade_date: date,
      instrument_id: spec.instrument !== "none" && instrumentId ? instrumentId : null,
      quantity: signedQuantity,
      price: spec.price && price.trim() ? parseDecimalInput(price) : null,
      amount: showAmount ? (spec.amountSign === -1 ? negate(rawAmount) : rawAmount) : "0",
      currency,
      book_cost: spec.bookCost && units && bookCost.trim() ? parseDecimalInput(bookCost) : null,
      description: description.trim() || null,
    };
    if (transaction) update.mutate({ id: transaction.id, ...body }, { onSuccess: onDone });
    else create.mutate(body, { onSuccess: onDone });
  };

  const instrumentOptions = (instruments.data ?? []).map((i) => ({
    value: i.id,
    label: `${i.name} (${i.currency})`,
  }));

  return (
    <View className="gap-4">
      <Text className="text-base font-semibold text-slate-900">
        {transaction ? "Edit transaction" : "Add a transaction"}
      </Text>
      <View className="flex-row flex-wrap gap-4">
        <Select label="Type" value={type} options={TYPE_OPTIONS} onChange={setType} className="min-w-[200px] flex-1" />
        <DateField label="Date" value={date} onChange={setDate} max={todayIso()} error={submitted ? errors.date : null} className="min-w-[180px] flex-1" />
      </View>
      {spec.instrument !== "none" ? (
        <Select
          label={spec.instrument === "required" ? "Instrument" : "Instrument (optional)"}
          value={instrumentId}
          options={instrumentOptions}
          onChange={setInstrumentId}
          allowEmpty={spec.instrument === "optional"}
          onClear={() => setInstrumentId("")}
          placeholder={spec.instrument === "optional" ? "None (cash)" : "Choose…"}
          error={submitted ? errors.instrument : null}
          hint={instrumentOptions.length ? undefined : "Add instruments on the Instruments page first."}
        />
      ) : null}
      <View className="flex-row flex-wrap gap-4">
        {units ? (
          <TextField
            label={spec.quantityLabel ?? "Units"}
            value={quantity}
            onChangeText={setQuantity}
            inputMode="decimal"
            error={submitted ? errors.quantity : null}
            className="min-w-[140px] flex-1"
          />
        ) : null}
        {spec.price && units ? (
          <TextField
            label={`Price per unit${instrument ? ` (${instrument.currency})` : ""}`}
            value={price}
            onChangeText={setPrice}
            inputMode="decimal"
            hint="Optional"
            error={submitted ? errors.price : null}
            className="min-w-[140px] flex-1"
          />
        ) : null}
      </View>
      {showAmount ? (
        <View className="flex-row flex-wrap gap-4">
          <TextField
            label={spec.amountLabel}
            value={amount}
            onChangeText={setAmount}
            inputMode="decimal"
            error={submitted ? errors.amount : null}
            className="min-w-[180px] flex-1"
          />
          <TextField
            label="Currency"
            value={currency}
            onChangeText={(v) => setCurrency(v.toUpperCase())}
            maxLength={3}
            autoCapitalize="characters"
            error={submitted ? errors.currency : null}
            className="w-28"
          />
        </View>
      ) : null}
      {spec.bookCost && units ? (
        <TextField
          label={`Book cost (${currency}, optional)`}
          value={bookCost}
          onChangeText={setBookCost}
          inputMode="decimal"
          hint="What you originally paid, for gains. Leave empty if unknown."
          error={submitted ? errors.bookCost : null}
        />
      ) : null}
      <TextField label="Note (optional)" value={description} onChangeText={setDescription} maxLength={300} />
      {mutation.error ? <Notice tone="error" message={mutation.error.message} /> : null}
      <View className="flex-row gap-3">
        <Button title={transaction ? "Save" : "Add transaction"} onPress={submit} loading={mutation.isPending} />
        <Button title="Cancel" variant="secondary" onPress={onDone} disabled={mutation.isPending} />
      </View>
    </View>
  );
}
