import type { Scenario, SolveMode, SolveResult } from "@fireplan/api-client";
import { useQueries } from "@tanstack/react-query";
import { useState } from "react";
import { ActivityIndicator, Text, View } from "react-native";

import { solveQueryOptions } from "@/api/planner";
import { Card, Checkbox, DataTable, Notice } from "@/components";
import { formatMoney } from "@/lib/money";
import { formatAgeMonths, formatPercent } from "@/lib/planner";

const MAX = 3;

function answer(mode: SolveMode, r: SolveResult): string {
  if (!r.feasible) return "Not sustainable";
  return mode === "spend"
    ? `${formatMoney(r.monthly_spend, "GBP", 0)}/month`
    : `Age ${formatAgeMonths(r.retirement_age_months)}`;
}

function steady(mode: SolveMode, r: SolveResult): string {
  if (mode === "spend") return `${formatMoney(r.deterministic_monthly_spend, "GBP", 0)}/month`;
  return r.deterministic_retirement_age_months != null
    ? `Age ${formatAgeMonths(r.deterministic_retirement_age_months)}`
    : "Not reachable";
}

/** Saved scenarios side by side, each at its own saved slider position (full quality). */
export function CompareCard({ scenarios, mode }: { scenarios: Scenario[]; mode: SolveMode }) {
  const [chosen, setChosen] = useState<string[]>([]);
  const picked = scenarios.filter((s) => chosen.includes(s.id));
  const results = useQueries({
    queries: picked.map((s) =>
      solveQueryOptions({
        scenario_id: s.id,
        mode,
        retirement_age_months: mode === "spend" ? s.params.retirement_age_months : null,
        monthly_spend: mode === "age" ? s.params.monthly_spend : null,
        quality: "full",
        sensitivities: false,
        channel: `compare-${s.id}`,
      }),
    ),
  });

  if (scenarios.length < 2) return null;
  const rows = picked.map((s, i) => ({ scenario: s, query: results[i] }));
  return (
    <Card
      title="Compare scenarios"
      description={`Pick up to ${MAX} saved scenarios. Each uses its saved settings and its saved ${
        mode === "spend" ? "retirement age" : "spending"
      }.`}
    >
      <View className="gap-4">
        <View className="gap-2">
          {scenarios.map((s) => (
            <Checkbox
              key={s.id}
              label={s.name}
              checked={chosen.includes(s.id)}
              disabled={!chosen.includes(s.id) && chosen.length >= MAX}
              onChange={(on) => setChosen(on ? [...chosen, s.id] : chosen.filter((id) => id !== s.id))}
            />
          ))}
        </View>
        {rows.length >= 2 ? (
          <DataTable
            rows={rows}
            rowKey={(r) => r.scenario.id}
            minWidth={620}
            columns={[
              { key: "name", title: "Scenario", render: (r) => r.scenario.name },
              {
                key: "at",
                title: mode === "spend" ? "Retiring at" : "Spending",
                width: 110,
                render: (r) =>
                  mode === "spend"
                    ? formatAgeMonths(r.scenario.params.retirement_age_months)
                    : formatMoney(r.scenario.params.monthly_spend, "GBP", 0),
              },
              {
                key: "answer",
                title: mode === "spend" ? "Can spend" : "Can retire",
                width: 140,
                render: (r) =>
                  r.query?.data ? (
                    answer(mode, r.query.data)
                  ) : r.query?.error ? (
                    <Text className="text-sm text-red-600">{r.query.error.message}</Text>
                  ) : (
                    <ActivityIndicator size="small" />
                  ),
              },
              {
                key: "success",
                title: "Success",
                width: 80,
                align: "right",
                render: (r) => (r.query?.data ? formatPercent(r.query.data.success_rate) : ""),
              },
              {
                key: "steady",
                title: "Steady returns",
                width: 130,
                render: (r) => (r.query?.data ? steady(mode, r.query.data) : ""),
              },
            ]}
          />
        ) : (
          <Notice message="Choose at least two scenarios." />
        )}
      </View>
    </Card>
  );
}
