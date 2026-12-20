import { Redirect, Slot, usePathname } from "expo-router";
import { View } from "react-native";

import { isApiError } from "@/api/errors";
import { useMe } from "@/api/queries";
import { ErrorState, FullScreenLoading } from "@/components";
import { MeProvider } from "@/features/auth/me-context";
import { AppShell } from "@/features/shell/AppShell";

/** Auth gate: everything in this group requires a session (`GET /api/me`). */
export default function AuthenticatedLayout() {
  const me = useMe();
  const pathname = usePathname();

  if (me.isPending) return <FullScreenLoading />;

  if (isApiError(me.error, 401)) {
    const params = pathname && pathname !== "/" ? { next: pathname } : undefined;
    return <Redirect href={{ pathname: "/login", params }} />;
  }

  // Other failures only block the app if we have never loaded the user (e.g. API unreachable).
  if (!me.data) {
    return (
      <View className="flex-1 items-center justify-center bg-slate-50 p-6">
        <ErrorState error={me.error} onRetry={() => void me.refetch()} className="w-full max-w-md" />
      </View>
    );
  }

  return (
    <MeProvider value={me.data}>
      <AppShell>
        <Slot />
      </AppShell>
    </MeProvider>
  );
}
