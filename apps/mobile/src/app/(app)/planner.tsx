import type { Scenario, ScenarioParams, SolveMode, SolveRequest } from "@fireplan/api-client";
import { router } from "expo-router";
import { useMemo, useState } from "react";
import { ActivityIndicator, Text, View } from "react-native";

import { isApiError } from "@/api/errors";
import { usePlannerPots, useScenarios, useSolve } from "@/api/planner";
import { usePeople } from "@/api/queries";
import { Button, Card, ErrorState, LoadingState, Notice, Screen, SegmentedControl, Slider } from "@/components";
import { CompareCard } from "@/features/planner/CompareCard";
import { PlanSettings } from "@/features/planner/PlanSettings";
import { AssumptionsFooter, Headline, PotsCard, ProjectionCard } from "@/features/planner/Results";
import { ScenarioBar } from "@/features/planner/ScenarioBar";
import { StreamsCard } from "@/features/planner/StreamsCard";
import { formatMoney } from "@/lib/money";
import { ageMonthsNow, clampStep, formatAgeMonths, primaryPerson, useDebounced } from "@/lib/planner";

/** Slider positions are remembered in the scenario but don't count as unsaved changes. */
function withoutSliders(p: ScenarioParams) {
  const { retirement_age_months: _a, monthly_spend: _s, ...rest } = p;
  return JSON.stringify(rest);
}

const SPEND_STEP = 50;

export default function PlannerScreen() {
  const people = usePeople();
  const scenarios = useScenarios();

  if (people.isPending || scenarios.isPending) {
    return (
      <Screen title="Planner" subtitle="What can I spend? When can I retire?">
        <LoadingState />
      </Screen>
    );
  }
  if (people.isError || scenarios.isError) {
    const error = people.error ?? scenarios.error;
    return (
      <Screen title="Planner" subtitle="What can I spend? When can I retire?">
        <ErrorState
          error={error}
          onRetry={() => {
            void people.refetch();
            void scenarios.refetch();
          }}
        />
      </Screen>
    );
  }
  if (people.data.length === 0) {
    return (
      <Screen title="Planner" subtitle="What can I spend? When can I retire?">
        <Card title="Add yourself first">
          <View className="gap-3">
            <Notice message="The planner needs at least one person with a date of birth: it drives pension access, State Pension age and how long the money must last." />
            <Button title="Go to Settings" className="self-start" onPress={() => router.push("/settings")} />
          </View>
        </Card>
      </Screen>
    );
  }
  return <Planner scenarios={scenarios.data} people={people.data} />;
}

function Planner({ scenarios, people }: { scenarios: Scenario[]; people: NonNullable<ReturnType<typeof usePeople>["data"]> }) {
  const livePots = usePlannerPots();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selected = scenarios.find((s) => s.id === selectedId) ?? scenarios.find((s) => s.is_default) ?? scenarios[0];
  const [draft, setDraft] = useState<ScenarioParams | null>(selected?.params ?? null);
  const [mode, setMode] = useState<SolveMode>("spend");
  const [dragging, setDragging] = useState(false);

  // Reset the draft when another scenario is chosen or the saved one changes on the server.
  const savedKey = selected ? `${selected.id}:${selected.updated_at}` : "";
  const [draftKey, setDraftKey] = useState(savedKey);
  if (draftKey !== savedKey) {
    setDraftKey(savedKey);
    setDraft(selected?.params ?? null);
  }

  const request = useMemo<SolveRequest | null>(() => {
    if (!selected || !draft) return null;
    return {
      scenario_id: selected.id,
      params: draft,
      mode,
      retirement_age_months: mode === "spend" ? draft.retirement_age_months : null,
      monthly_spend: mode === "age" ? draft.monthly_spend : null,
      quality: dragging ? "draft" : "full",
      sensitivities: !dragging,
      channel: "planner",
    };
  }, [selected, draft, mode, dragging]);
  const debounced = useDebounced(request, dragging ? 120 : 300);
  const solve = useSolve(debounced);

  if (!selected || !draft) return null;
  const dirty = withoutSliders(draft) !== withoutSliders(selected.params);
  const primary = primaryPerson(people);
  const nowMonths = primary ? ageMonthsNow(primary.date_of_birth) : 0;
  const maxAge = draft.max_retirement_age_years * 12;
  const minAge = Math.min(nowMonths, maxAge);
  const spendNow = Number(draft.monthly_spend); // slider position only
  const spendMax = Math.max(15_000, Math.ceil(spendNow / 1000) * 1000);
  const result = solve.data;
  const solveError = solve.error && !isApiError(solve.error, 409) ? solve.error : null;
  const update = (patch: Partial<ScenarioParams>) => setDraft({ ...draft, ...patch });

  return (
    <Screen title="Planner" subtitle="What can I spend? When can I retire?">
      <ScenarioBar
        scenarios={scenarios}
        selected={selected}
        draft={draft}
        dirty={dirty}
        onSelect={setSelectedId}
        onDiscard={() => setDraft(selected.params)}
      />

      <Card>
        <View className="gap-5">
          <SegmentedControl<SolveMode>
            value={mode}
            onChange={setMode}
            options={[
              { value: "spend", label: "What can I spend?" },
              { value: "age", label: "When can I retire?" },
            ]}
          />
          {mode === "spend" ? (
            <Slider
              label={`${primary?.name ?? "Primary"} retires at`}
              value={clampStep(draft.retirement_age_months, minAge, maxAge, 1)}
              min={minAge}
              max={maxAge}
              step={1}
              bigStep={12}
              format={(m) => `Age ${formatAgeMonths(m)}`}
              onChange={(m, final) => {
                setDragging(!final);
                update({ retirement_age_months: m });
              }}
            />
          ) : (
            <Slider
              label="Spending (after tax, per month)"
              value={clampStep(spendNow, 0, spendMax, SPEND_STEP)}
              min={0}
              max={spendMax}
              step={SPEND_STEP}
              bigStep={500}
              format={(v) => formatMoney(String(v), "GBP", 0)}
              onChange={(v, final) => {
                setDragging(!final);
                update({ monthly_spend: String(v) });
              }}
            />
          )}
          <View className="flex-row items-center gap-2">
            {solve.isFetching ? <ActivityIndicator size="small" color="#0f766e" /> : null}
            <Text className="text-xs text-slate-500">
              {solve.isFetching
                ? dragging
                  ? "Updating…"
                  : "Refining with 10,000 simulated paths…"
                : result
                  ? `${result.assumptions.n_paths.toLocaleString("en-GB")} simulated paths · ${result.elapsed_ms} ms`
                  : ""}
            </Text>
          </View>
          {solveError ? (
            <Notice tone="error" message={solveError.message} />
          ) : result && result.mode === mode ? (
            <Headline mode={mode} result={result} />
          ) : !solve.isFetching && !result ? null : (
            <LoadingState />
          )}
        </View>
      </Card>

      {result && result.mode === mode ? (
        <ProjectionCard
          result={result}
          retirementAgeMonths={mode === "spend" ? draft.retirement_age_months : result.retirement_age_months}
        />
      ) : null}

      <StreamsCard streams={draft.streams ?? []} people={people} onChange={(streams) => update({ streams })} />
      <PlanSettings params={draft} people={people} onChange={setDraft} />
      <PotsCard
        pots={result?.pots ?? livePots.data ?? []}
        people={people}
        pinnedAt={selected.pinned ? selected.snapshot_at : null}
      />
      <CompareCard scenarios={scenarios} mode={mode} />
      <AssumptionsFooter result={result} />
    </Screen>
  );
}
