import { useQueryClient } from "@tanstack/react-query";
import { Redirect, Slot, usePathname } from "expo-router";
import { useEffect, useState } from "react";
import { View } from "react-native";

import { isApiError } from "@/api/errors";
import { queryKeys, useMe } from "@/api/queries";
import { ErrorState, FullScreenLoading } from "@/components";
import { MeProvider } from "@/features/auth/me-context";
import { AppShell } from "@/features/shell/AppShell";

/** Auth gate: everything in this group requires a session (`GET /api/me`). */
export default function AuthenticatedLayout() {
  const queryClient = useQueryClient();
  const me = useMe();
  const pathname = usePathname();
  const signedOut = me.data === null; // logged out here (`useLogout`)
  const sessionEnded = !signedOut && isApiError(me.error, 401);

  // The page to come back to after signing in again. Once the session has ended the gate stops
  // rendering the group's navigator, and the pathname falls back to the group's index ("/"), so
  // keep the last one seen before that.
  const [returnTo, setReturnTo] = useState(pathname);
  if (!sessionEnded && !signedOut && pathname !== returnTo) setReturnTo(pathname);

  // After a logout: drop the old session's cached data, now that the page that used it has
  // unmounted (dropping it while mounted would refetch it with the ended session). A mutation
  // still in flight could write to the cache after this, so signing in also clears it
  // (`useLocalLogin`; OIDC reloads the page): keep that as the backstop.
  useEffect(() => {
    if (signedOut) {
      queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== queryKeys.me[0] });
      queryClient.getMutationCache().clear();
    }
  }, [signedOut, queryClient]);

  if (signedOut) return <Redirect href="/login" />;

  if (me.isPending) return <FullScreenLoading />;

  if (sessionEnded) {
    const params = returnTo && returnTo !== "/" ? { next: returnTo } : undefined;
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
