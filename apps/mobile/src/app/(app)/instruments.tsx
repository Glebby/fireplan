import type { CatalogueEntry, Instrument, LookupHit } from "@fireplan/api-client";
import { useState } from "react";
import { Text, View } from "react-native";

import {
  useCatalogue,
  useCreateInstrument,
  useDeleteInstrument,
  useInstrumentLookup,
  useInstruments,
} from "@/api/portfolio";
import { useHousehold } from "@/api/queries";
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
  SegmentedControl,
  TextField,
} from "@/components";
import { CorporateActionsCard } from "@/features/instruments/CorporateActions";
import { InstrumentForm } from "@/features/instruments/InstrumentForm";
import { PricesPanel } from "@/features/instruments/PricesPanel";
import { ASSET_CLASS_LABELS, INSTRUMENT_KIND_LABELS, PRICE_SOURCE_LABELS } from "@/lib/labels";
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
  const [filter, setFilter] = useState<"all" | "guessed">("all");
  const all = instruments.data ?? [];
  const guessed = all.filter((i) => i.allocation_guessed).length;
  const list = filter === "guessed" ? all.filter((i) => i.allocation_guessed) : all;

  return (
    <Screen title="Instruments" subtitle="Funds, ETFs, shares and bonds you hold, with their asset-class split.">
      <AddInstrumentCard owned={all} onCustom={() => setPanel({ mode: "custom" })} />

      <Card
        title="Your instruments"
        action={guessed ? <Badge label={`${guessed} asset class${guessed === 1 ? "" : "es"} to check`} tone="warning" /> : undefined}
      >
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
        {guessed ? (
          <View className="mb-3 gap-2">
            <SegmentedControl
              label="Show"
              options={[
                { value: "all", label: `All (${all.length})` },
                { value: "guessed", label: `Asset class guessed (${guessed})` },
              ]}
              value={filter}
              onChange={setFilter}
            />
            {filter === "guessed" ? (
              <Text className="text-sm text-slate-600">
                These splits were guessed from the instrument&apos;s name. Check each one with Edit and save it, so the
                planner uses the right asset classes.
              </Text>
            ) : null}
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
                badges={[
                  ...(instrument.allocation_guessed
                    ? [<Badge key="guessed" label="Asset class guessed — check" tone="warning" />]
                    : []),
                  ...instrument.symbols.map((s) => <Badge key={`${s.source}:${s.symbol}`} label={s.symbol} />),
                ]}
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

      <CorporateActionsCard instruments={all} />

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

function AddInstrumentCard({ owned, onCustom }: { owned: Instrument[]; onCustom: () => void }) {
  const [query, setQuery] = useState("");
  const [searched, setSearched] = useState("");
  const catalogue = useCatalogue(query.trim());
  const household = useHousehold();
  const lookupEnabled = household.data?.instrument_lookup_enabled ?? false;
  const online = useInstrumentLookup(lookupEnabled ? searched : "");
  const create = useCreateInstrument();
  const has = (e: CatalogueEntry) => owned.some((i) => i.isin === e.isin && i.currency === e.currency);
  const hasHit = (h: LookupHit) =>
    owned.some((i) =>
      i.symbols.some((s) => s.symbol === h.symbol || (h.exchange === "LSE" && s.source === "yahoo" && s.symbol === `${h.ticker}.L`)),
    );
  const search = () => setSearched(query.trim());
  const hits = online.data?.hits ?? [];

  return (
    <Card
      title="Add an instrument"
      description="Common UK ETFs and funds come with their ISIN, Yahoo symbol and asset-class split filled in. For anything else, search online."
      action={<Button title="Custom instrument" size="sm" variant="secondary" onPress={onCustom} />}
    >
      <View className="gap-3">
        <View className="flex-row flex-wrap items-end gap-3">
          <TextField
            label="Search the catalogue"
            value={query}
            onChangeText={setQuery}
            onSubmitEditing={lookupEnabled ? search : undefined}
            placeholder="Name, ticker or ISIN"
            className="min-w-[240px] flex-1"
          />
          {lookupEnabled ? (
            <Button
              title="Search online"
              variant="secondary"
              disabled={query.trim().length < 2}
              loading={online.isFetching}
              onPress={search}
            />
          ) : null}
        </View>
        {!lookupEnabled && household.data ? (
          <Text className="text-sm text-slate-500">Online search is turned off in Settings.</Text>
        ) : null}
        {create.error ? <Notice tone="error" message={create.error.message} /> : null}
        {(catalogue.data ?? []).slice(0, query.trim() ? 20 : 6).map((entry, index, rows) => (
          <ListRow
            key={entry.ticker}
            last={index === rows.length - 1 && !searched}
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
        {lookupEnabled && searched ? (
          <View className="gap-2 border-t border-slate-200 pt-3">
            <Text className="text-sm font-medium text-slate-700">{`Found online for “${searched}”`}</Text>
            {online.isError ? <Notice tone="error" message={online.error.message} /> : null}
            {online.isSuccess && hits.length === 0 ? (
              <Text className="text-sm text-slate-500">Nothing found. Try the ticker or ISIN, or add a custom instrument.</Text>
            ) : null}
            {hits.slice(0, 10).map((hit, index, rows) => (
              <ListRow
                key={`${hit.provider}:${hit.symbol}`}
                last={index === rows.length - 1}
                title={hit.name}
                subtitle={[
                  [hit.ticker, hit.exchange, hit.currency].filter(Boolean).join(" · "),
                  hit.isin,
                  INSTRUMENT_KIND_LABELS[hit.kind],
                  `${allocationSummary(hit.allocation)} (guessed)`,
                ]
                  .filter(Boolean)
                  .join(" · ")}
                badges={[<Badge key="online" label="Online" tone="brand" />]}
                actions={
                  hasHit(hit) ? (
                    <Badge label="Added" tone="success" />
                  ) : (
                    <Button
                      title="Add"
                      size="sm"
                      accessibilityLabel={`Add ${hit.name} (${hit.symbol})`}
                      loading={create.isPending && create.variables.online?.symbol === hit.symbol}
                      onPress={() => create.mutate({ online: { provider: hit.provider, symbol: hit.symbol } })}
                    />
                  )
                }
              />
            ))}
          </View>
        ) : null}
      </View>
    </Card>
  );
}
