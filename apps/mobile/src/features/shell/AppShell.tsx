import { router, usePathname, type Href } from "expo-router";
import { useState, type ReactNode } from "react";
import { Pressable, Text, View, useWindowDimensions } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { useLogout } from "@/api/queries";
import { Button, ConfirmDialog } from "@/components";
import { useCurrentMe } from "@/features/auth/me-context";
import { cn } from "@/lib/cn";

const NAV_ITEMS: { href: Href; path: string; label: string; short: string }[] = [
  { href: "/", path: "/", label: "Dashboard", short: "Home" },
  { href: "/accounts", path: "/accounts", label: "Accounts", short: "Accounts" },
  { href: "/instruments", path: "/instruments", label: "Instruments", short: "Funds" },
  { href: "/imports", path: "/imports", label: "Imports", short: "Import" },
  { href: "/planner", path: "/planner", label: "Planner", short: "Plan" },
  { href: "/settings", path: "/settings", label: "Settings", short: "Settings" },
];

/** Breakpoint (px) above which the sidebar replaces the bottom tab bar. */
const WIDE = 768;

function isActive(pathname: string, path: string): boolean {
  return path === "/" ? pathname === "/" : pathname === path || pathname.startsWith(`${path}/`);
}

function useSignOut() {
  const logout = useLogout();
  // A failed logout leaves the session valid: say so, rather than seeming to sign out. The
  // dialog stays open while retrying.
  const [failed, setFailed] = useState(false);
  // On success the auth gate goes to the login screen (see `useLogout`).
  const signOut = () =>
    logout.mutate(undefined, {
      onSuccess: () => setFailed(false),
      onError: () => setFailed(true),
    });
  const dialog = (
    <ConfirmDialog
      visible={failed}
      title="Couldn't log out"
      message="The server didn't confirm the logout, so you're still signed in. Check your connection and try again."
      confirmLabel="Try again"
      cancelLabel="Close"
      loading={logout.isPending}
      error={logout.error}
      onConfirm={signOut}
      onCancel={() => {
        if (logout.isPending) return; // Escape / back while retrying: let it finish
        setFailed(false);
        logout.reset();
      }}
    />
  );
  return { signOut, pending: logout.isPending, dialog };
}

interface ShellProps {
  children: ReactNode;
  signOut: () => void;
  pending: boolean;
}

export function AppShell({ children }: { children: ReactNode }) {
  const { width } = useWindowDimensions();
  // Signing out lives here, not in a shell: resizing across WIDE swaps the shells, which would
  // lose a logout in progress (its result and failure dialog).
  const { signOut, pending, dialog } = useSignOut();
  const Shell = width >= WIDE ? WideShell : NarrowShell;
  return (
    <>
      <Shell signOut={signOut} pending={pending}>
        {children}
      </Shell>
      {dialog}
    </>
  );
}

function WideShell({ children, signOut, pending }: ShellProps) {
  const me = useCurrentMe();
  const pathname = usePathname();

  return (
    <View className="flex-1 flex-row bg-slate-50">
      <View
        accessibilityRole="navigation"
        className="w-60 justify-between border-r border-slate-200 bg-white px-4 py-6"
      >
        <View className="gap-6">
          <View className="gap-0.5 px-2">
            <Text className="text-xl font-bold text-brand-700">fireplan</Text>
            <Text className="text-sm text-slate-500" numberOfLines={1}>
              {me.household.name}
            </Text>
          </View>
          <View className="gap-1">
            {NAV_ITEMS.map((item) => {
              const active = isActive(pathname, item.path);
              return (
                <Pressable
                  key={item.path}
                  role="link"
                  aria-current={active ? "page" : undefined}
                  onPress={() => router.navigate(item.href)}
                  className={cn(
                    "rounded-lg px-3 py-2",
                    active ? "bg-brand-50" : "web:hover:bg-slate-100",
                  )}
                >
                  <Text
                    className={cn(
                      "text-base",
                      active ? "font-semibold text-brand-800" : "text-slate-700",
                    )}
                  >
                    {item.label}
                  </Text>
                </Pressable>
              );
            })}
          </View>
        </View>
        <View className="gap-3 border-t border-slate-200 px-2 pt-4">
          <View>
            <Text className="text-sm font-medium text-slate-800" numberOfLines={1}>
              {me.user.name ?? me.user.email}
            </Text>
            {me.user.name ? (
              <Text className="text-xs text-slate-500" numberOfLines={1}>
                {me.user.email}
              </Text>
            ) : null}
          </View>
          <Button title="Log out" variant="secondary" size="sm" onPress={signOut} loading={pending} />
        </View>
      </View>
      <View className="flex-1">{children}</View>
    </View>
  );
}

function NarrowShell({ children, signOut, pending }: ShellProps) {
  const pathname = usePathname();
  const insets = useSafeAreaInsets();

  return (
    <View className="flex-1 bg-slate-50">
      <View
        style={{ paddingTop: insets.top }}
        className="flex-row items-center justify-between border-b border-slate-200 bg-white px-4"
      >
        <Text className="py-3 text-lg font-bold text-brand-700">fireplan</Text>
        <Button title="Log out" variant="ghost" size="sm" onPress={signOut} loading={pending} />
      </View>
      <View className="flex-1">{children}</View>
      <View
        accessibilityRole="tablist"
        style={{ paddingBottom: insets.bottom }}
        className="flex-row border-t border-slate-200 bg-white"
      >
        {NAV_ITEMS.map((item) => {
          const active = isActive(pathname, item.path);
          return (
            <Pressable
              key={item.path}
              role="tab"
              aria-selected={active}
              onPress={() => router.navigate(item.href)}
              className="flex-1 items-center py-3"
            >
              <View
                className={cn("mb-1 h-1 w-8 rounded-full", active ? "bg-brand-600" : "bg-transparent")}
              />
              <Text
                numberOfLines={1}
                className={cn("text-xs", active ? "font-semibold text-brand-800" : "text-slate-600")}
              >
                {item.short}
              </Text>
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}
