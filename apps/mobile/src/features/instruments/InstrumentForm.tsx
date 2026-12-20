import type {
  AssetClass,
  Instrument,
  InstrumentCreate,
  InstrumentKind,
  PriceSource,
  SymbolSource,
} from "@fireplan/api-client";
import { useState } from "react";
import { Text, View } from "react-native";

import { useCreateInstrument, useUpdateInstrument } from "@/api/portfolio";
import { Button, DateField, Notice, Select, TextField } from "@/components";
import {
  ASSET_CLASS_LABELS,
  INSTRUMENT_KIND_LABELS,
  PRICE_SOURCE_LABELS,
  options,
} from "@/lib/labels";
import { fractionToPercent, parseDecimalInput, percentToFraction, percentsTotal100 } from "@/lib/money";

interface AllocationRow {
  assetClass: AssetClass | "";
  percent: string;
}

const ISIN = /^[A-Z]{2}[A-Z0-9]{9}\d$/;

export interface InstrumentFormProps {
  instrument?: Instrument;
  onDone: () => void;
}

export function InstrumentForm({ instrument, onDone }: InstrumentFormProps) {
  const create = useCreateInstrument();
  const update = useUpdateInstrument();
  const mutation = instrument ? update : create;
  const symbol = (source: SymbolSource) => instrument?.symbols.find((s) => s.source === source)?.symbol ?? "";

  const [name, setName] = useState(instrument?.name ?? "");
  const [isin, setIsin] = useState(instrument?.isin ?? "");
  const [kind, setKind] = useState<InstrumentKind>(instrument?.kind ?? "etf");
  const [currency, setCurrency] = useState(instrument?.currency ?? "GBP");
  const [priceSource, setPriceSource] = useState<PriceSource>(instrument?.price_source ?? "yahoo");
  const [yahoo, setYahoo] = useState(symbol("yahoo"));
  const [eodhd, setEodhd] = useState(symbol("eodhd"));
  const [coupon, setCoupon] = useState(instrument?.coupon_rate ?? "");
  const [maturity, setMaturity] = useState(instrument?.maturity_date ?? "");
  const [allocation, setAllocation] = useState<AllocationRow[]>(
    instrument?.allocation.map((a) => ({ assetClass: a.asset_class, percent: fractionToPercent(a.weight) })) ?? [
      { assetClass: "", percent: "100" },
    ],
  );
  const [submitted, setSubmitted] = useState(false);

  const fractions = allocation.map((a) => percentToFraction(a.percent));
  const errors = {
    name: name.trim() ? null : "Enter a name.",
    isin: !isin.trim() || ISIN.test(isin.trim().toUpperCase()) ? null : "An ISIN is 12 characters, e.g. GB00B3TYHH97.",
    currency: /^[A-Z]{3}$/.test(currency) ? null : "Use a 3-letter code (GBX for pence).",
    symbol:
      priceSource === "yahoo" && !yahoo.trim()
        ? "Enter the Yahoo symbol, e.g. VWRL.L."
        : priceSource === "eodhd" && !eodhd.trim()
          ? "Enter the EODHD symbol, e.g. VWRL.LSE."
          : null,
    allocation:
      allocation.some((a) => !a.assetClass) || fractions.some((f) => f === null)
        ? "Choose an asset class and percentage for each row."
        : new Set(allocation.map((a) => a.assetClass)).size !== allocation.length
          ? "Use each asset class once."
          : !percentsTotal100(allocation.map((a) => a.percent))
            ? "Percentages must add up to 100."
            : null,
    coupon: coupon.trim() && parseDecimalInput(coupon) === null ? "Enter a number, e.g. 4.25." : null,
  };
  const otherSymbols = instrument?.symbols.filter((s) => s.source !== "yahoo" && s.source !== "eodhd") ?? [];

  const submit = () => {
    setSubmitted(true);
    if (Object.values(errors).some(Boolean)) return;
    const body: InstrumentCreate = {
      name: name.trim(),
      isin: isin.trim() ? isin.trim().toUpperCase() : null,
      kind,
      currency,
      price_source: priceSource,
      coupon_rate: coupon.trim() ? parseDecimalInput(coupon) : null,
      maturity_date: maturity || null,
      symbols: [
        ...(yahoo.trim() ? [{ source: "yahoo" as const, symbol: yahoo.trim() }] : []),
        ...(eodhd.trim() ? [{ source: "eodhd" as const, symbol: eodhd.trim() }] : []),
        ...otherSymbols,
      ],
      allocation: allocation.map((a, i) => ({ asset_class: a.assetClass as AssetClass, weight: fractions[i] ?? "0" })),
    };
    if (instrument) update.mutate({ id: instrument.id, ...body }, { onSuccess: onDone });
    else create.mutate(body, { onSuccess: onDone });
  };

  return (
    <View className="gap-4">
      <Text className="text-base font-semibold text-slate-900">
        {instrument ? `Edit ${instrument.name}` : "Add a custom instrument"}
      </Text>
      <TextField label="Name" value={name} onChangeText={setName} maxLength={200} error={submitted ? errors.name : null} />
      <View className="flex-row flex-wrap gap-4">
        <TextField label="ISIN (optional)" value={isin} onChangeText={(v) => setIsin(v.toUpperCase())} maxLength={12}
          autoCapitalize="characters" error={submitted ? errors.isin : null} className="min-w-[180px] flex-1" />
        <Select label="Kind" value={kind} options={options(INSTRUMENT_KIND_LABELS)} onChange={setKind}
          className="min-w-[140px] flex-1" />
        <TextField label="Quote currency" value={currency} onChangeText={(v) => setCurrency(v.toUpperCase())} maxLength={3}
          autoCapitalize="characters" hint="GBX = pence" error={submitted ? errors.currency : null} className="w-32" />
      </View>
      <View className="flex-row flex-wrap gap-4">
        <Select label="Prices from" value={priceSource} options={options(PRICE_SOURCE_LABELS)} onChange={setPriceSource}
          className="min-w-[160px] flex-1" />
        <TextField label="Yahoo symbol" value={yahoo} onChangeText={setYahoo} maxLength={60} placeholder="e.g. VWRL.L"
          className="min-w-[140px] flex-1" />
        <TextField label="EODHD symbol" value={eodhd} onChangeText={setEodhd} maxLength={60} placeholder="e.g. VWRL.LSE"
          className="min-w-[140px] flex-1" />
      </View>
      {submitted && errors.symbol ? <Notice tone="error" message={errors.symbol} /> : null}

      <View className="gap-2">
        <Text className="text-sm font-medium text-slate-700">Asset classes (for the planner)</Text>
        {allocation.map((row, index) => (
          <View key={index} className="flex-row items-end gap-2">
            <Select
              label={`Class ${index + 1}`}
              value={row.assetClass}
              options={options(ASSET_CLASS_LABELS)}
              onChange={(value) =>
                setAllocation((rows) => rows.map((r, i) => (i === index ? { ...r, assetClass: value } : r)))
              }
              className="flex-1"
            />
            <TextField
              label="%"
              value={row.percent}
              onChangeText={(value) =>
                setAllocation((rows) => rows.map((r, i) => (i === index ? { ...r, percent: value } : r)))
              }
              inputMode="decimal"
              className="w-24"
            />
            {allocation.length > 1 ? (
              <Button title="Remove" variant="ghost" size="sm"
                onPress={() => setAllocation((rows) => rows.filter((_, i) => i !== index))} />
            ) : null}
          </View>
        ))}
        <Button title="Add asset class" variant="secondary" size="sm" className="self-start"
          onPress={() => setAllocation((rows) => [...rows, { assetClass: "", percent: "" }])} />
        {submitted && errors.allocation ? <Notice tone="error" message={errors.allocation} /> : null}
      </View>

      {kind === "bond" ? (
        <View className="flex-row flex-wrap gap-4">
          <TextField label="Coupon (% a year)" value={coupon} onChangeText={setCoupon} inputMode="decimal"
            error={submitted ? errors.coupon : null} className="min-w-[140px] flex-1" />
          <DateField label="Maturity date" value={maturity} onChange={setMaturity} className="min-w-[180px] flex-1" />
        </View>
      ) : null}
      {mutation.error ? <Notice tone="error" message={mutation.error.message} /> : null}
      <View className="flex-row gap-3">
        <Button title={instrument ? "Save" : "Add instrument"} onPress={submit} loading={mutation.isPending} />
        <Button title="Cancel" variant="secondary" onPress={onDone} disabled={mutation.isPending} />
      </View>
    </View>
  );
}
