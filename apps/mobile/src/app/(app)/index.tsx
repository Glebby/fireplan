import { Card, Notice, Screen } from "@/components";
import { useCurrentMe } from "@/features/auth/me-context";

export default function DashboardScreen() {
  const me = useCurrentMe();
  return (
    <Screen title="Dashboard" subtitle={me.household.name}>
      <Card title="Portfolio">
        <Notice
          message="Portfolio arrives in milestone 2: accounts, transactions, imports and valuations."
        />
      </Card>
    </Screen>
  );
}
