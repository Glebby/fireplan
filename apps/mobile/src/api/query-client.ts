import { QueryCache, QueryClient } from "@tanstack/react-query";

import { isApiError } from "./errors";
import { queryKeys } from "./queries";

function shouldRetry(failureCount: number, error: unknown): boolean {
  // Client errors (401, 403, 404, 409, 422…) won't fix themselves.
  if (isApiError(error) && error.status >= 400 && error.status < 500) return false;
  return failureCount < 2;
}

export function createQueryClient(): QueryClient {
  const queryClient: QueryClient = new QueryClient({
    queryCache: new QueryCache({
      onError: (error, query) => {
        // A session that expires mid-use: re-check /me, which sends the auth gate to /login.
        if (isApiError(error, 401) && query.queryKey[0] !== queryKeys.me[0]) {
          void queryClient.invalidateQueries({ queryKey: queryKeys.me });
        }
      },
    }),
    defaultOptions: {
      queries: { retry: shouldRetry, staleTime: 30_000 },
      mutations: { retry: false },
    },
  });
  return queryClient;
}
