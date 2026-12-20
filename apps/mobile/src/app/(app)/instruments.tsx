import type { CatalogueEntry, Instrument } from "@fireplan/api-client";
import { useState } from "react";
import { View } from "react-native";

import { useCatalogue, useCreateInstrument, useDeleteInstrument, useInstruments } from "@/api/portfolio";
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  EmptyRow,
  ErrorState,
  ListRow,
  LoadingState,
  Notice,
  Screen,
  TextField,
} from "@/components";
import { InstrumentForm } from "@/features/instruments/InstrumentForm";
import { PricesPanel } from "@/features/instruments/PricesPanel";
import { ASSET_CLASS_LABELS, PRICE_SOURCE_LABELS } from "@/lib/labels";
import { fractionToPercent } from "@/lib/money";

function allocationSummary(allocation: { asset_class: keyof typeof ASSET_CLASS_LABELS; weight: string }[]) {
  return allocation.map((a) => `${fractionToPercent(a.weight)}% ${ASSET_CLASS_LABELS[a.asset_class]}`).join(", ");
}

type Panel = { mode: "custom" } | { mode: "edit"; instrument: Instrument } | { mode: "prices"; instrument: Instrument } | null;

export default function InstrumentsScreen() {
  const instruments = useInstruments();
  const remove = useDeleteInstrument();
  const [panel, setPanel] = useState<Panel>(null);
  const [deleting, setDeleting] = useState<Instrument | null>(null);
  const list = instruments.data ?? [];

  return (
    <Screen title="Instruments" subtitle="Funds, ETFs, shares and bonds you hold, with their asset-class split.">
      <CatalogueCard owned={list} onCustom={() => setPanel({ mode: "custom" })} />

      <Card title="Your instruments">
        {panel ? (
          <View className="mb-4 rounded-lg border border-slate-200 bg-slate-50 p-4">
            {panel.mode === "prices" ? (
              <PricesPanel instrument={panel.instrument} onClose={() => setPanel(null)} />
            ) : (
              <InstrumentForm
                key={panel.mode === "edit" ? panel.instrument.id : "custom"}
                instrument={panel.mode === "edit" ? panel.instrument : undefined}
                onDone={() => setPanel(null)}
              />
            )}
          </View>
        ) : null}
        {instruments.isPending ? (
          <LoadingState />
        ) : instruments.isError ? (
          <ErrorState error={instruments.error} onRetry={() => void instruments.refetch()} />
        ) : list.length === 0 ? (
          <EmptyRow message="No instruments yet. Add one from the catalogue above, or a custom one." />
        ) : (
          <View>
            {list.map((instrument, index) => (
              <ListRow
                key={instrument.id}
                last={index === list.length - 1}
                title={instrument.name}
                subtitle={[
                  instrument.isin,
                  instrument.currency,
                  `prices: ${PRICE_SOURCE_LABELS[instrument.price_source]}`,
                  allocationSummary(instrument.allocation),
                ]
                  .filter(Boolean)
                  .join(" · ")}
                badges={instrument.symbols.map((s) => (
                  <Badge key={`${s.source}:${s.symbol}`} label={s.symbol} />
                ))}
                actions={
                  <>
                    <Button title="Prices" size="sm" variant="ghost" onPress={() => setPanel({ mode: "prices", instrument })} />
                    <Button title="Edit" size="sm" variant="secondary" onPress={() => setPanel({ mode: "edit", instrument })} />
                    <Button
                      title="Delete"
                      size="sm"
                      variant="secondary"
                      onPress={() => {
                        remove.reset();
                        setDeleting(instrument);
                      }}
                    />
                  </>
                }
              />
            ))}
          </View>
        )}
      </Card>

      <ConfirmDialog
        visible={deleting !== null}
        title={`Delete ${deleting?.name ?? "instrument"}?`}
        message="Instruments used in transactions can't be deleted. Prices for this instrument are deleted too."
        confirmLabel="Delete"
        destructive
        loading={remove.isPending}
        error={remove.error}
        onCancel={() => setDeleting(null)}
        onConfirm={() => deleting && remove.mutate(deleting.id, { onSuccess: () => setDeleting(null) })}
      />
    </Screen>
  );
}

function CatalogueCard({ owned, onCustom }: { owned: Instrument[]; onCustom: () => void }) {
  const [query, setQuery] = useState("");
  const catalogue = useCatalogue(query.trim());
  const create = useCreateInstrument();
  const has = (e: CatalogueEntry) => owned.some((i) => i.isin === e.isin && i.currency === e.currency);

  return (
    <Card
      title="Add an instrument"
      description="Common UK ETFs and funds come with their ISIN, Yahoo symbol and asset-class split filled in."
      action={<Button title="Custom instrument" size="sm" variant="secondary" onPress={onCustom} />}
    >
      <View className="gap-3">
        <TextField label="Search the catalogue" value={query} onChangeText={setQuery} placeholder="Name, ticker or ISIN" />
        {create.error ? <Notice tone="error" message={create.error.message} /> : null}
        {(catalogue.data ?? []).slice(0, query.trim() ? 20 : 6).map((entry, index, rows) => (
          <ListRow
            key={entry.ticker}
            last={index === rows.length - 1}
            title={`${entry.ticker} · ${entry.name}`}
            subtitle={`${entry.isin} · ${entry.currency} · ${allocationSummary(entry.allocation)}`}
            actions={
              has(entry) ? (
                <Badge label="Added" tone="success" />
              ) : (
                <Button
                  title="Add"
                  size="sm"
                  loading={create.isPending && create.variables.catalogue_ticker === entry.ticker}
                  onPress={() => create.mutate({ catalogue_ticker: entry.ticker })}
                />
              )
            }
          />
        ))}
      </View>
    </Card>
  );
}
