import { Screen } from "@/components";
import { BackupSection } from "@/features/settings/BackupSection";
import { HouseholdSection } from "@/features/settings/HouseholdSection";
import { InvitationsSection } from "@/features/settings/InvitationsSection";
import { MembersSection } from "@/features/settings/MembersSection";
import { PeopleSection } from "@/features/settings/PeopleSection";
import { ProvidersSection } from "@/features/settings/ProvidersSection";

export default function SettingsScreen() {
  return (
    <Screen
      title="Settings"
      subtitle="Your household, the people the planner models, your providers, and who can sign in."
    >
      <HouseholdSection />
      <PeopleSection />
      <ProvidersSection />
      <MembersSection />
      <InvitationsSection />
      <BackupSection />
    </Screen>
  );
}
