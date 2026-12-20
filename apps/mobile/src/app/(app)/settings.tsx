import { Screen } from "@/components";
import { HouseholdSection } from "@/features/settings/HouseholdSection";
import { InvitationsSection } from "@/features/settings/InvitationsSection";
import { MembersSection } from "@/features/settings/MembersSection";
import { PeopleSection } from "@/features/settings/PeopleSection";

export default function SettingsScreen() {
  return (
    <Screen title="Settings" subtitle="Your household, the people the planner models, and who can sign in.">
      <HouseholdSection />
      <PeopleSection />
      <MembersSection />
      <InvitationsSection />
    </Screen>
  );
}
