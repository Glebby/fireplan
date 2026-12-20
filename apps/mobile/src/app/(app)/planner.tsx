import { Text } from "react-native";

import { Card, Notice, Screen } from "@/components";

export default function PlannerScreen() {
  return (
    <Screen title="Planner" subtitle="What can I spend? When can I retire?">
      <Card title="Retirement planner">
        <Notice message="Retirement planner arrives in milestone 3." />
      </Card>
      <Text className="text-center text-xs text-slate-400">
        fireplan is not financial advice. Projections are estimates based on assumptions.
      </Text>
    </Screen>
  );
}
