import type { Instrument, Price } from "@fireplan/api-client";
import { useState } from "react";
import { Text, View } from "react-native";

import { useDeletePrice, usePrices, usePutPrice } from "@/api/portfolio";
import { Badge, Button, DataTable, DateField, ErrorState, LoadingState, Notice, TextField } from "@/components";
import { formatDate, parseIsoDate, todayIso } from "@/lib/dates";
import { PRICE_SOURCE_LABELS } from "@/lib/labels";
import { formatPrice, parseDecimalInput } from "@/lib/money";

export function PricesPanel({ instrument, onClose }: { instrument: Instrument; onClose: () => void }) {
  const prices = usePrices(instrument.id);
  const put = usePutPrice(instrument.id);
  const remove = useDeletePrice(instrument.id);
  const [date, setDate] = useState(todayIso());
  const [close, setClose] = useState("");
  const [submitted, setSubmitted] = useState(false);

  const parsed = parseDecimalInput(close);
  const valid = parseIsoDate(date) && parsed && !parsed.startsWith("-") && parsed !== "0";

  return (
    <View className="gap-4">
      <View className="flex-row items-center justify-between">
        <Text className="text-base font-semibold text-slate-900">Prices: {instrument.name}</Text>
        <Button title="Close" variant="ghost" size="sm" onPress={onClose} />
      </View>
      <Text className="text-sm text-slate-500">
        {instrument.price_source === "manual"
          ? "This instrument has manual prices only."
          : `Prices are fetched daily from ${PRICE_SOURCE_LABELS[instrument.price_source]}. Manual prices you enter take precedence.`}
      </Text>
      <View className="flex-row flex-wrap items-start gap-4">
        <DateField label="Date" value={date} onChange={setDate} max={todayIso()} className="min-w-[180px] flex-1" />
        <TextField
          label={`Close (${instrument.currency})`}
          value={close}
          onChangeText={setClose}
          inputMode="decimal"
          error={submitted && !valid ? "Enter a positive price." : null}
          className="min-w-[140px] flex-1"
        />
      </View>
      {put.error ? <Notice tone="error" message={put.error.message} /> : null}
      <Button
        title="Save price"
        className="self-start"
        loading={put.isPending}
        onPress={() => {
          setSubmitted(true);
          if (!valid || !parsed) return;
          put.mutate({ price_date: date, close: parsed }, { onSuccess: () => { setClose(""); setSubmitted(false); } });
        }}
      />
      {prices.isPending ? (
        <LoadingState />
      ) : prices.isError ? (
        <ErrorState error={prices.error} onRetry={() => void prices.refetch()} />
      ) : (
        <DataTable<Price>
          rows={prices.data}
          rowKey={(p) => p.price_date}
          minWidth={420}
          empty="No prices yet. They're fetched after the instrument is first used in a transaction."
          columns={[
            { key: "date", title: "Date", width: 120, render: (p) => formatDate(p.price_date) },
            { key: "close", title: "Close", width: 120, align: "right", render: (p) => formatPrice(p.close, instrument.currency) },
            { key: "source", title: "Source", render: (p) => <Badge label={PRICE_SOURCE_LABELS[p.source]} tone={p.source === "manual" ? "brand" : "neutral"} /> },
            {
              key: "actions",
              title: "",
              width: 90,
              align: "right",
              render: (p) =>
                p.source === "manual" ? (
                  <Button title="Delete" variant="ghost" size="sm" onPress={() => remove.mutate(p.price_date)} />
                ) : null,
            },
          ]}
        />
      )}
    </View>
  );
}
