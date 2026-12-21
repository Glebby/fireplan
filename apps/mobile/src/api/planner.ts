import type { ScenarioCreate, ScenarioUpdate, SolveRequest } from "@fireplan/api-client";
import { keepPreviousData, skipToken, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "./client";
import { isApiError, unwrap } from "./errors";

export const plannerKeys = {
  all: ["planner"] as const,
  scenarios: ["planner", "scenarios"] as const,
  presets: ["planner", "presets"] as const,
  // The planner reads the ledger, so pots live under "ledger" and refresh with it.
  pots: ["ledger", "planner-pots"] as const,
  solve: (request: SolveRequest) => ["ledger", "planner-solve", request] as const,
};

export function useScenarios() {
  return useQuery({
    queryKey: plannerKeys.scenarios,
    queryFn: () => unwrap(api.GET("/api/planner/scenarios")),
  });
}

export function usePresets() {
  return useQuery({
    queryKey: plannerKeys.presets,
    queryFn: () => unwrap(api.GET("/api/planner/presets")),
    staleTime: Infinity,
  });
}

export function usePlannerPots() {
  return useQuery({
    queryKey: plannerKeys.pots,
    queryFn: () => unwrap(api.GET("/api/planner/pots")),
  });
}

function useScenarioMutation<Vars, Data>(request: (vars: Vars) => Promise<Data>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: request,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: plannerKeys.scenarios });
    },
  });
}

export function useCreateScenario() {
  return useScenarioMutation((body: ScenarioCreate) => unwrap(api.POST("/api/planner/scenarios", { body })));
}

export function useUpdateScenario() {
  return useScenarioMutation(({ id, ...body }: ScenarioUpdate & { id: string }) =>
    unwrap(api.PATCH("/api/planner/scenarios/{scenario_id}", { params: { path: { scenario_id: id } }, body })),
  );
}

export function useDeleteScenario() {
  return useScenarioMutation((id: string) =>
    unwrap(api.DELETE("/api/planner/scenarios/{scenario_id}", { params: { path: { scenario_id: id } } })),
  );
}

export function usePinScenario() {
  return useScenarioMutation(({ id, pin }: { id: string; pin: boolean }) =>
    pin
      ? unwrap(api.POST("/api/planner/scenarios/{scenario_id}/pin", { params: { path: { scenario_id: id } } }))
      : unwrap(api.DELETE("/api/planner/scenarios/{scenario_id}/pin", { params: { path: { scenario_id: id } } })),
  );
}

/**
 * A solve, cached per request. Draft solves (2,000 paths) run while a slider moves, full ones
 * (10,000) when it is released. Requests on one channel supersede each other on the server: a
 * superseded solve answers 409, which is never retried (a newer request is already on its way).
 * The previous result stays on screen until the new one arrives.
 */
export function solveQueryOptions(request: SolveRequest) {
  return {
    queryKey: plannerKeys.solve(request),
    queryFn: ({ signal }: { signal: AbortSignal }) =>
      unwrap(api.POST("/api/planner/solve", { body: request, signal })),
    staleTime: 5 * 60_000,
    retry: (count: number, error: Error) => !isApiError(error, 409) && !isApiError(error, 422) && count < 1,
  };
}

export function useSolve(request: SolveRequest | null) {
  const options = request ? solveQueryOptions(request) : null;
  return useQuery({
    queryKey: request ? plannerKeys.solve(request) : ["planner-solve-disabled"],
    queryFn: options ? options.queryFn : skipToken,
    staleTime: 5 * 60_000,
    retry: options?.retry ?? false,
    placeholderData: keepPreviousData,
  });
}
