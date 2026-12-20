import type { Me } from "@fireplan/api-client";
import { createContext, useContext } from "react";

const MeContext = createContext<Me | null>(null);

export const MeProvider = MeContext.Provider;

/** The signed-in user and household. Only usable below the auth gate. */
export function useCurrentMe(): Me {
  const me = useContext(MeContext);
  if (!me) throw new Error("useCurrentMe must be used inside the authenticated app layout");
  return me;
}

export function useIsAdmin(): boolean {
  return useCurrentMe().user.role === "admin";
}
