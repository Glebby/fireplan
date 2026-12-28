import { loginUrl } from "@fireplan/api-client";
import * as Linking from "expo-linking";
import { Redirect, router, useLocalSearchParams, type Href } from "expo-router";
import { useState } from "react";
import { Platform, ScrollView, Text, View } from "react-native";

import { API_BASE_URL } from "@/api/client";
import { useLocalLogin, useMe, useProviders } from "@/api/queries";
import { Button, Card, ErrorState, LoadingState, Notice, TextField } from "@/components";

const LOGIN_ERRORS: Record<string, string> = {
  not_allowed:
    "This account isn't allowed to sign in to this fireplan. Ask your household admin to invite you, or check FIREPLAN_ALLOWED_EMAILS.",
  unverified_email:
    "Your sign-in provider didn't confirm that your email address is verified, so fireplan can't use it.",
  oidc: "Sign-in with your identity provider didn't complete. Please try again.",
};

/** Only same-app relative paths, mirroring the backend's open-redirect guard. */
function safeNext(next: string | undefined): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) return "/";
  if (next.startsWith("/login")) return "/";
  return next;
}

function startOidcLogin(providerId: string, next: string) {
  const url = loginUrl(API_BASE_URL, providerId, next);
  if (Platform.OS === "web") {
    window.location.assign(url);
  } else {
    // Native session hand-off (bearer token) lands in v2; this opens the browser flow.
    void Linking.openURL(url);
  }
}

export default function LoginScreen() {
  const params = useLocalSearchParams<{ error?: string; next?: string }>();
  const next = safeNext(params.next);
  const me = useMe();
  const providers = useProviders();

  // Only a session that is valid now: after a failed re-check (e.g. a 401 once the session
  // ended), TanStack Query keeps the old user in `me.data`, and redirecting on that would bounce
  // straight back to the auth gate, which redirects here again, in a loop.
  // After a logout `me.data` is null. A sign-in error (from the OIDC callback) is shown even if
  // an older session is still valid.
  if (me.isSuccess && me.data && !params.error) return <Redirect href={next as Href} />;

  const errorMessage = params.error
    ? (LOGIN_ERRORS[params.error] ?? "Sign-in failed. Please try again.")
    : null;

  return (
    <ScrollView
      className="flex-1 bg-slate-50"
      contentContainerClassName="flex-grow items-center justify-center px-4 py-10"
    >
      <View className="w-full max-w-sm gap-6">
        <View className="items-center gap-1">
          <Text className="text-3xl font-bold text-brand-700">fireplan</Text>
          <Text className="text-center text-base text-slate-500">
            Your household portfolio and retirement planner
          </Text>
        </View>

        <Card>
          <View className="gap-4">
            <Text accessibilityRole="header" className="text-lg font-semibold text-slate-900">
              Sign in
            </Text>
            {errorMessage ? <Notice tone="error" message={errorMessage} /> : null}

            {providers.isPending ? (
              <LoadingState />
            ) : providers.isError ? (
              <ErrorState error={providers.error} onRetry={() => void providers.refetch()} />
            ) : (
              <>
                {providers.data.oidc.map((provider) => (
                  <Button
                    key={provider.id}
                    title={`Continue with ${provider.name}`}
                    variant="secondary"
                    onPress={() => startOidcLogin(provider.id, next)}
                  />
                ))}
                {providers.data.local_enabled ? (
                  <LocalLoginForm next={next} divider={providers.data.oidc.length > 0} />
                ) : null}
                {providers.data.oidc.length === 0 && !providers.data.local_enabled ? (
                  <Notice
                    tone="warning"
                    title="No sign-in methods configured"
                    message="Set FIREPLAN_GOOGLE_CLIENT_ID and FIREPLAN_GOOGLE_CLIENT_SECRET (or FIREPLAN_OIDC_ISSUER, FIREPLAN_OIDC_CLIENT_ID and FIREPLAN_OIDC_CLIENT_SECRET), or a break-glass local admin with FIREPLAN_LOCAL_ADMIN_EMAIL and FIREPLAN_LOCAL_ADMIN_PASSWORD_HASH, then restart the server. See .env.example."
                  />
                ) : null}
              </>
            )}
          </View>
        </Card>

        <Text className="text-center text-xs leading-5 text-slate-400">
          fireplan is not financial advice. Projections are estimates based on assumptions.
        </Text>
      </View>
    </ScrollView>
  );
}

function LocalLoginForm({ next, divider }: { next: string; divider: boolean }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const login = useLocalLogin();

  const submit = () => {
    if (!email.trim() || !password) return;
    login.mutate(
      { email: email.trim(), password },
      { onSuccess: () => router.replace(next as Href) },
    );
  };

  return (
    <View className="gap-4">
      {divider ? (
        <View className="flex-row items-center gap-3">
          <View className="h-px flex-1 bg-slate-200" />
          <Text className="text-xs uppercase tracking-wide text-slate-400">Local admin</Text>
          <View className="h-px flex-1 bg-slate-200" />
        </View>
      ) : null}
      <TextField
        label="Email"
        value={email}
        onChangeText={setEmail}
        autoCapitalize="none"
        autoComplete="email"
        keyboardType="email-address"
        inputMode="email"
        returnKeyType="next"
      />
      <TextField
        label="Password"
        value={password}
        onChangeText={setPassword}
        secureTextEntry
        autoComplete="current-password"
        returnKeyType="go"
        onSubmitEditing={submit}
      />
      {login.error ? <Notice tone="error" message={login.error.message} /> : null}
      <Button
        title="Sign in"
        onPress={submit}
        loading={login.isPending}
        disabled={!email.trim() || !password}
      />
    </View>
  );
}
