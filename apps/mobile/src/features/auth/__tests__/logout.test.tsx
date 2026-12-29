import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, fireEvent, waitFor } from "@testing-library/react-native";
import React from "react";
import { Text, Pressable, View } from "react-native";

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
    unwrap: async <T,>(request: Promise<{ data?: T; response: Response }>) => {
      const result = await request;
      if (!result.response.ok) {
        throw new ApiError(result.response.status, `Request failed (HTTP ${result.response.status})`);
      }
      return result.data as T;
    },
    detailMessage: () => "Request failed",
  };
});

jest.mock("@/api/client", () => ({
  api: {
    POST: jest.fn(),
  },
}));

import { api } from "@/api/client";
import { queryKeys, useLogout, useMe } from "@/api/queries";

const mockPost = api.POST as jest.Mock;

function LogoutTest() {
  const me = useMe();
  const logout = useLogout();
  return (
    <View>
      <Text testID="me-data">{me.data === null ? "null" : me.data ? "signed-in" : "undefined"}</Text>
      {logout.error ? <Text testID="logout-error">{(logout.error as Error).message}</Text> : null}
      <Pressable testID="logout-btn" onPress={() => logout.mutate()}>
        <Text>Log out</Text>
      </Pressable>
    </View>
  );
}

async function renderLogoutTest() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: Infinity },
      mutations: { retry: false },
    },
  });
  queryClient.setQueryData(queryKeys.me, {
    user: { id: "u1", email: "dev@example.com", role: "admin" },
    household: { id: "h1", name: "Test", base_currency: "GBP" },
  });
  const result = await render(
    <QueryClientProvider client={queryClient}>
      <LogoutTest />
    </QueryClientProvider>,
  );
  return { queryClient, ...result };
}

beforeEach(() => {
  jest.clearAllMocks();
});

describe("useLogout", () => {
  it("sets me.data to null on success (triggers auth gate redirect)", async () => {
    mockPost.mockResolvedValue({ data: undefined, error: undefined, response: { ok: true, status: 200 } });
    const { queryClient, getByTestId } = await renderLogoutTest();
    expect(getByTestId("me-data").props.children).toBe("signed-in");

    fireEvent.press(getByTestId("logout-btn"));

    await waitFor(() => {
      expect(queryClient.getQueryData(queryKeys.me)).toBeNull();
    });
  });

  it("shows an error and stays signed in when the logout request fails", async () => {
    mockPost.mockResolvedValue({ data: undefined, error: undefined, response: { ok: false, status: 500 } });
    const { queryClient, getByTestId } = await renderLogoutTest();

    fireEvent.press(getByTestId("logout-btn"));

    await waitFor(() => {
      expect(getByTestId("logout-error")).toBeTruthy();
    });
    expect(getByTestId("logout-error").props.children).toMatch(/Request failed/);
    expect(queryClient.getQueryData(queryKeys.me)).not.toBeNull();
  });
});
