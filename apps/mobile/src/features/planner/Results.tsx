import type { Person, PlannerPot, SolveMode, SolveResult } from "@fireplan/api-client";
import { useState } from "react";
import { Text, View } from "react-native";

import { Badge, Card, DataTable, Notice, SegmentedControl, Stat } from "@/components";
import { formatDate } from "@/lib/dates";
import { formatMoney } from "@/lib/money";
import {
  POT_WRAPPER_LABELS,
  PRESET_LABELS,
  formatAgeMonths,
  formatAgeYears,
  formatPercent,
  personName,
} from "@/lib/planner";

import { FanChart, IncomeChart } from "./charts";

const perMonth = (v: string | null | undefined) => (v == null ? "—" : `${formatMoney(v, "GBP", 0)}/month`);

/** The headline answer for the current slider position, with the deterministic one alongside. */
export function Headline({ mode, result }: { mode: SolveMode; result: SolveResult }) {
  const target = formatPercent(result.target);
  const horizon = result.assumptions.horizon_age_years;
  if (!result.feasible) {
    const message =
      mode === "spend"
        ? `Even very low spending doesn't reach the ${target} target at this retirement age.`
        : `This spending doesn't reach the ${target} target by the latest retirement age.` +
          (result.best_success_rate
            ? ` The best is ${formatPercent(result.best_success_rate)}${
                result.best_retirement_age_months != null
                  ? ` (retiring at ${formatAgeMonths(result.best_retirement_age_months)})`
                  : ""
              }.`
            : "");
    return (
      <View className="gap-3">
        <Notice tone="warning" title="Not sustainable" message={message} />
        <Levers mode={mode} result={result} />
      </View>
    );
  }
  return (
    <View className="gap-4">
      <View className="flex-row flex-wrap gap-x-10 gap-y-4">
        {mode === "spend" ? (
          <Stat
            className="min-w-[220px] flex-1"
            label="You can spend"
            value={perMonth(result.monthly_spend)}
            hint={`After tax, in today's money. Lasts to age ${horizon} in ${formatPercent(result.success_rate)} of simulated markets.`}
          />
        ) : (
          <Stat
            className="min-w-[220px] flex-1"
            label="You can retire at"
            value={`Age ${formatAgeMonths(result.retirement_age_months)}`}
            hint={`Lasts to age ${horizon} in ${formatPercent(result.success_rate)} of simulated markets.`}
          />
        )}
        <Stat
          className="min-w-[220px] flex-1"
          label={`With ${PRESET_LABELS[result.assumptions.market_preset].toLowerCase()} returns every year`}
          value={
            mode === "spend"
              ? perMonth(result.deterministic_monthly_spend)
              : result.deterministic_retirement_age_months != null
                ? `Age ${formatAgeMonths(result.deterministic_retirement_age_months)}`
                : "Not reachable"
          }
          hint="A single steady-returns projection, for comparison. Real markets vary."
        />
      </View>
      <Levers mode={mode} result={result} />
    </View>
  );
}

/** Levers: Mode A varies the retirement age (shows the spend), Mode B the spend (shows the age). */
function Levers({ mode, result }: { mode: SolveMode; result: SolveResult }) {
  if (result.sensitivities.length === 0) return null;
  const target = formatPercent(result.target);
  return (
    <View className="gap-1">
      <Text className="text-sm font-semibold text-slate-700">What would change it</Text>
      {result.sensitivities.map((s) => {
        let outcome: string;
        if (mode === "spend") {
          outcome = s.monthly_spend != null ? `you could spend ${perMonth(s.monthly_spend)}` : "no answer";
        } else if (!result.feasible) {
          outcome =
            s.retirement_age_months != null
              ? `retire at ${formatAgeMonths(s.retirement_age_months)}`
              : `still short of ${target} (best ${formatPercent(s.success_rate)})`;
        } else {
          outcome = `${formatPercent(s.success_rate)} success`;
        }
        return (
          <Text key={s.label} className="text-sm text-slate-600">
            • {s.label}: {outcome}
          </Text>
        );
      })}
    </View>
  );
}

export function ProjectionCard({ result, retirementAgeMonths }: { result: SolveResult; retirementAgeMonths: number | null }) {
  const [view, setView] = useState<"wealth" | "income">("wealth");
  const ev = result.evaluation;
  if (!ev) return null;
  return (
    <Card title="Projection" description="Simulated with the answer above. All figures in today's money.">
      <View className="gap-4">
        <SegmentedControl
          value={view}
          onChange={setView}
          options={[
            { value: "wealth", label: "Wealth" },
            { value: "income", label: "Income sources" },
          ]}
        />
        {view === "wealth" ? (
          <FanChart points={ev.fan} retirementAge={retirementAgeMonths == null ? null : retirementAgeMonths / 12} />
        ) : (
          <IncomeChart rows={ev.income} />
        )}
        <View className="flex-row flex-wrap gap-8">
          <Stat label="Median left at the end" value={formatMoney(ev.median_legacy, "GBP", 0)} />
          <Stat label="Poor markets (10th percentile)" value={formatMoney(ev.p10_legacy, "GBP", 0)} />
          {ev.essentials_success_rate != null ? (
            <Stat label="Essentials covered" value={formatPercent(ev.essentials_success_rate)} />
          ) : null}
          {ev.depletion_p50_age_years != null ? (
            <Stat
              label="If it runs out, typically at"
              value={`Age ${formatAgeYears(ev.depletion_p50_age_years)}`}
            />
          ) : null}
        </View>
        {result.notes.length ? (
          <View className="gap-1">
            {result.notes.map((n) => (
              <Text key={n} className="text-xs text-slate-500">
                {n}
              </Text>
            ))}
          </View>
        ) : null}
      </View>
    </Card>
  );
}

export function PotsCard({
  pots,
  people,
  pinnedAt,
}: {
  pots: PlannerPot[];
  people: Person[];
  pinnedAt: string | null;
}) {
  return (
    <Card
      title="Starting pots"
      description="Accounts marked “include in planner”, grouped by person and tax wrapper. Joint accounts are split equally; DB pensions and property are left out (add DB pensions as income)."
    >
      <View className="gap-3">
        {pinnedAt ? (
          <Notice
            tone="info"
            message={`This scenario uses pots frozen on ${formatDate(pinnedAt.slice(0, 10))}, not your live portfolio.`}
          />
        ) : null}
        {pots.some((p) => p.allocation_guessed) ? (
          <Notice
            tone="warning"
            message="Some holdings have asset classes guessed from their names. Check them on the Instruments page (filter: asset class guessed) so the projection uses the right mix."
          />
        ) : null}
        <DataTable
          rows={pots}
          rowKey={(p) => `${p.owner_person_id}:${p.wrapper}`}
          minWidth={340}
          empty="No accounts are included in the planner yet."
          columns={[
            { key: "who", title: "Person", render: (p) => personName(people, p.owner_person_id) },
            { key: "wrapper", title: "Wrapper", width: 110, render: (p) => POT_WRAPPER_LABELS[p.wrapper] },
            {
              key: "value",
              title: "Value",
              width: 130,
              align: "right",
              render: (p) => (
                <View className="flex-row items-center gap-2">
                  {p.estimated ? <Badge label="estimate" tone="warning" /> : null}
                  <Text className="text-sm text-slate-800">{formatMoney(p.value, "GBP", 0)}</Text>
                </View>
              ),
            },
          ]}
        />
      </View>
    </Card>
  );
}

export function AssumptionsFooter({ result }: { result: SolveResult | undefined }) {
  const a = result?.assumptions;
  return (
    <View className="gap-1">
      {a ? (
        <Text className="text-center text-xs text-slate-500">
          {PRESET_LABELS[a.market_preset]} market assumptions · inflation {formatPercent(a.cpi, 1)} ·{" "}
          {a.n_paths.toLocaleString("en-GB")} simulated paths (seed {a.seed}) · from {formatDate(a.start)} · UK income
          tax, NI and CGT rules. Sources and caveats: docs/assumptions.md.
        </Text>
      ) : null}
      <Text className="text-center text-xs text-slate-400">
        fireplan is not financial advice. Projections are estimates based on assumptions that will turn out wrong
        in some way; review them regularly.
      </Text>
    </View>
  );
}
