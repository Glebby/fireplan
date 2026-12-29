// React 19 overlapping-act workaround: fake timers + split renders.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, act } from "@testing-library/react-native";
import React from "react";

const mockReplace = jest.fn();
const mockUseLocalSearchParams = jest.fn().mockReturnValue({});

jest.mock("expo-router", () => ({
  Redirect: ({ href }: { href: string }) => {
    const React = require("react");
    const { Text } = require("react-native");
    return React.createElement(Text, { testID: "redirect" }, String(href));
  },
  router: { replace: (...args: unknown[]) => mockReplace(...args) },
  useLocalSearchParams: () => mockUseLocalSearchParams(),
}));

jest.mock("expo-linking", () => ({
  openURL: jest.fn(),
}));

const mockUseMe = jest.fn();
const mockUseProviders = jest.fn();
const mockUseLocalLogin = jest.fn();

jest.mock("@/api/queries", () => ({
  useMe: () => mockUseMe(),
  useProviders: () => mockUseProviders(),
  useLocalLogin: () => mockUseLocalLogin(),
}));

jest.mock("@/api/client", () => ({
  API_BASE_URL: "http://127.0.0.1:8000",
}));

jest.mock("@fireplan/api-client", () => ({
  loginUrl: (base: string, provider: string, next: string) => `${base}/api/auth/${provider}/login?next=${next}`,
}));

jest.mock("@/components", () => {
  const React = require("react");
  const { Text, TextInput, Pressable, View } = require("react-native");
  return {
    Button: ({ title, onPress, disabled, loading }: { title: string; onPress?: () => void; disabled?: boolean; loading?: boolean }) =>
      React.createElement(Pressable, { onPress, disabled: disabled || loading, accessibilityRole: "button" },
        React.createElement(Text, {}, title)),
    Card: ({ children }: { children: React.ReactNode }) => React.createElement(View, {}, children),
    ErrorState: ({ error }: { error: unknown }) =>
      React.createElement(Text, { testID: "error-state" }, String((error as Error)?.message ?? error)),
    LoadingState: () => React.createElement(Text, {}, "Loading\u2026"),
    Notice: ({ message, tone }: { message: string; tone?: string }) =>
      React.createElement(Text, { testID: `notice-${tone ?? "info"}` }, message),
    TextField: ({ label, value, onChangeText, secureTextEntry, onSubmitEditing }: {
      label: string; value: string; onChangeText: (t: string) => void;
      secureTextEntry?: boolean; onSubmitEditing?: () => void;
    }) =>
      React.createElement(View, {},
        React.createElement(Text, {}, label),
        React.createElement(TextInput, {
          testID: `field-${label.toLowerCase()}`,
          value,
          onChangeText,
          secureTextEntry,
          onSubmitEditing,
        })),
  };
});

import LoginScreen from "../login";

async function renderLogin() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const result = await render(
    React.createElement(QueryClientProvider, { client: queryClient }, React.createElement(LoginScreen)),
  );
  await act(() => { jest.runAllTimers(); });
  return result;
}

function setDefaults() {
  mockUseLocalSearchParams.mockReturnValue({});
  mockUseMe.mockReturnValue({ isSuccess: false, data: undefined });
  mockUseProviders.mockReturnValue({
    isPending: false,
    isError: false,
    data: { oidc: [], local_enabled: true },
  });
  mockUseLocalLogin.mockReturnValue({
    mutate: jest.fn(),
    isPending: false,
    error: null,
  });
}

beforeEach(() => {
  jest.useFakeTimers();
  setDefaults();
});

afterEach(async () => {
  await act(() => { jest.runAllTimers(); });
  cleanup();
  jest.useRealTimers();
});

describe("LoginScreen", () => {
  it("renders the sign-in heading", async () => {
    const { getByRole } = await renderLogin();
    expect(getByRole("header", { name: "Sign in" })).toBeTruthy();
  });

  it("redirects when already signed in with no error", async () => {
    mockUseMe.mockReturnValue({ isSuccess: true, data: { user: { id: "u1" } } });
    const { getByTestId } = await renderLogin();
    expect(getByTestId("redirect")).toBeTruthy();
  });

  it("does not redirect when signed in but an error param is present", async () => {
    mockUseMe.mockReturnValue({ isSuccess: true, data: { user: { id: "u1" } } });
    mockUseLocalSearchParams.mockReturnValue({ error: "oidc" });
    const { queryByTestId, getByTestId } = await renderLogin();
    expect(queryByTestId("redirect")).toBeNull();
    expect(getByTestId("notice-error")).toBeTruthy();
  });

  it("preserves the next param through safeNext", async () => {
    mockUseLocalSearchParams.mockReturnValue({ next: "/accounts/123" });
    mockUseMe.mockReturnValue({ isSuccess: true, data: { user: { id: "u1" } } });
    const { getByTestId } = await renderLogin();
    expect(getByTestId("redirect").props.children).toContain("/accounts/123");
  });

  it("sanitises double-slash redirect", async () => {
    mockUseLocalSearchParams.mockReturnValue({ next: "//evil.com" });
    mockUseMe.mockReturnValue({ isSuccess: true, data: { user: { id: "u1" } } });
    const { getByTestId } = await renderLogin();
    expect(getByTestId("redirect").props.children).not.toContain("evil");
  });

  it("sanitises backslash-based redirect", async () => {
    mockUseLocalSearchParams.mockReturnValue({ next: "/\\evil.com" });
    mockUseMe.mockReturnValue({ isSuccess: true, data: { user: { id: "u1" } } });
    const { getByTestId } = await renderLogin();
    expect(getByTestId("redirect").props.children).not.toContain("evil");
  });

  it("does not redirect back to /login", async () => {
    mockUseLocalSearchParams.mockReturnValue({ next: "/login?loop=1" });
    mockUseMe.mockReturnValue({ isSuccess: true, data: { user: { id: "u1" } } });
    const { getByTestId } = await renderLogin();
    expect(getByTestId("redirect").props.children).not.toContain("login");
  });

  it("shows the local login form when local_enabled", async () => {
    const { getByTestId } = await renderLogin();
    expect(getByTestId("field-email")).toBeTruthy();
    expect(getByTestId("field-password")).toBeTruthy();
  });

  it("calls login.mutate on sign-in", async () => {
    const mutateFn = jest.fn();
    mockUseLocalLogin.mockReturnValue({ mutate: mutateFn, isPending: false, error: null });
    const { getByTestId, getByRole } = await renderLogin();

    await act(() => {
      fireEvent.changeText(getByTestId("field-email"), "dev@example.com");
      fireEvent.changeText(getByTestId("field-password"), "secret");
    });
    await act(() => { jest.runAllTimers(); });
    await act(() => {
      fireEvent.press(getByRole("button", { name: "Sign in" }));
    });
    await act(() => { jest.runAllTimers(); });

    expect(mutateFn).toHaveBeenCalledWith(
      { email: "dev@example.com", password: "secret" },
      expect.objectContaining({ onSuccess: expect.any(Function) }),
    );
  });

  it("shows login error from mutation", async () => {
    mockUseLocalLogin.mockReturnValue({
      mutate: jest.fn(),
      isPending: false,
      error: new Error("Invalid credentials"),
    });
    const { getByTestId } = await renderLogin();
    expect(getByTestId("notice-error")).toBeTruthy();
    expect(getByTestId("notice-error").props.children).toBe("Invalid credentials");
  });

  it("shows OIDC buttons when providers exist", async () => {
    mockUseProviders.mockReturnValue({
      isPending: false,
      isError: false,
      data: {
        oidc: [{ id: "google", name: "Google" }],
        local_enabled: false,
      },
    });
    const { getByText } = await renderLogin();
    expect(getByText("Continue with Google")).toBeTruthy();
  });

  it("shows no-methods notice when nothing is configured", async () => {
    mockUseProviders.mockReturnValue({
      isPending: false,
      isError: false,
      data: { oidc: [], local_enabled: false },
    });
    const { getByTestId } = await renderLogin();
    expect(getByTestId("notice-warning")).toBeTruthy();
  });

  it("shows known error messages from URL params", async () => {
    mockUseLocalSearchParams.mockReturnValue({ error: "not_allowed" });
    const { getByTestId } = await renderLogin();
    expect(getByTestId("notice-error")).toBeTruthy();
    expect(getByTestId("notice-error").props.children).toMatch(/household admin/i);
  });

  it("shows generic error for unknown error codes", async () => {
    mockUseLocalSearchParams.mockReturnValue({ error: "unknown_code" });
    const { getByTestId } = await renderLogin();
    expect(getByTestId("notice-error")).toBeTruthy();
    expect(getByTestId("notice-error").props.children).toMatch(/Sign-in failed/);
  });
});
