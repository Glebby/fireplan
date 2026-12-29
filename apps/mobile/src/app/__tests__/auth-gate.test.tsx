import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react-native";
import React from "react";

const mockRedirect = jest.fn(() => null);
const mockSlot = jest.fn(() => null);
const mockUsePathname = jest.fn(() => "/accounts");

jest.mock("expo-router", () => ({
  Redirect: (props: Record<string, unknown>) => {
    mockRedirect(props);
    return null;
  },
  Slot: () => mockSlot(),
  usePathname: () => mockUsePathname(),
}));

const mockUseMe = jest.fn();
jest.mock("@/api/queries", () => ({
  queryKeys: { me: ["me"] },
  useMe: () => mockUseMe(),
}));

jest.mock("@/api/errors", () => {
  class ApiError extends Error {
    readonly status: number;
    constructor(status: number, message: string) {
      super(message);
      this.name = "ApiError";
      this.status = status;
    }
  }
  return {
    ApiError,
    isApiError: (error: unknown, status?: number): error is InstanceType<typeof ApiError> =>
      error instanceof ApiError && (status === undefined || error.status === status),
    errorMessage: (e: unknown) => (e instanceof Error ? e.message : "Something went wrong."),
  };
});

jest.mock("@/components", () => {
  const React = require("react");
  const { Text } = require("react-native");
  return {
    ErrorState: ({ error }: { error: unknown }) =>
      React.createElement(Text, { testID: "error-state" }, String((error as Error)?.message ?? error)),
    FullScreenLoading: () =>
      React.createElement(Text, { testID: "loading" }, "Loading\u2026"),
  };
});

jest.mock("@/features/auth/me-context", () => ({
  MeProvider: ({ children }: { children: unknown }) => children,
}));

jest.mock("@/features/shell/AppShell", () => ({
  AppShell: ({ children }: { children: unknown }) => children,
}));

import { ApiError } from "@/api/errors";
import AuthenticatedLayout from "../(app)/_layout";

async function renderGate() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return await render(
    React.createElement(
      QueryClientProvider,
      { client: queryClient },
      React.createElement(AuthenticatedLayout),
    ),
  );
}

const ME_DATA = {
  user: { id: "u1", email: "dev@example.com", role: "admin" as const },
  household: { id: "h1", name: "Test", base_currency: "GBP" },
};

beforeEach(() => {
  jest.clearAllMocks();
});

describe("Auth gate", () => {
  it("shows loading while the session is pending", async () => {
    mockUseMe.mockReturnValue({ isPending: true, data: undefined, error: null, isSuccess: false });
    const { getByTestId } = await renderGate();
    expect(getByTestId("loading")).toBeTruthy();
  });

  it("renders the app when the user is signed in", async () => {
    mockUseMe.mockReturnValue({ isPending: false, data: ME_DATA, error: null, isSuccess: true });
    await renderGate();
    expect(mockRedirect).not.toHaveBeenCalled();
  });

  it("redirects to /login after logout (data=null)", async () => {
    mockUseMe.mockReturnValue({ isPending: false, data: null, error: null, isSuccess: true });
    await renderGate();
    expect(mockRedirect).toHaveBeenCalledWith(expect.objectContaining({ href: "/login" }));
  });

  it("redirects to /login with next param when session expires (401 with stale data)", async () => {
    const error = new ApiError(401, "Session expired");
    mockUseMe.mockReturnValue({ isPending: false, data: ME_DATA, error, isSuccess: false });
    mockUsePathname.mockReturnValue("/accounts");
    await renderGate();
    expect(mockRedirect).toHaveBeenCalledWith(
      expect.objectContaining({
        href: expect.objectContaining({ pathname: "/login", params: { next: "/accounts" } }),
      }),
    );
  });

  it("does not loop: 401 + stale cache does not redirect back to the app", async () => {
    const error = new ApiError(401, "Session expired");
    mockUseMe.mockReturnValue({ isPending: false, data: ME_DATA, error, isSuccess: false });
    await renderGate();
    const redirectCalls = mockRedirect.mock.calls;
    for (const [props] of redirectCalls) {
      const href = typeof props.href === "string" ? props.href : props.href?.pathname;
      expect(href).toBe("/login");
    }
  });

  it("shows error state for non-401 errors without data", async () => {
    const error = new ApiError(500, "Server error");
    mockUseMe.mockReturnValue({ isPending: false, data: undefined, error, isSuccess: false });
    const { getByTestId } = await renderGate();
    expect(getByTestId("error-state")).toBeTruthy();
  });
});
