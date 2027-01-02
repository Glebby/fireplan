import type {
  HouseholdUpdate,
  Me,
  PersonCreate,
  PersonUpdate,
  UserRole,
} from "@fireplan/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "./client";
import { unwrap } from "./errors";

export const queryKeys = {
  providers: ["auth", "providers"] as const,
  me: ["me"] as const,
  household: ["household"] as const,
  people: ["people"] as const,
  members: ["members"] as const,
  invitations: ["invitations"] as const,
};

// --- auth ---------------------------------------------------------------------------

export function useProviders() {
  return useQuery({
    queryKey: queryKeys.providers,
    queryFn: () => unwrap(api.GET("/api/auth/providers")),
    staleTime: 5 * 60_000,
  });
}

/** The signed-in user. `null` once they log out here (`useLogout`), until the next sign-in. */
export function useMe() {
  return useQuery({
    queryKey: queryKeys.me,
    queryFn: (): Promise<Me | null> => unwrap(api.GET("/api/me")),
    staleTime: 60_000,
  });
}

export function useLocalLogin() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { email: string; password: string }) =>
      unwrap(api.POST("/api/auth/local", { body })),
    onSuccess: (me) => {
      // Drop anything cached under an earlier session that ended without a logout: it may be
      // another user's household.
      queryClient.clear();
      queryClient.setQueryData(queryKeys.me, me);
    },
  });
}

export function useLogout() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => unwrap(api.POST("/api/auth/logout")),
    // Only once the server has ended the session: if the request failed, the user is still
    // signed in (the session cookie is still valid), and the app says so.
    onSuccess: async () => {
      // Mark the session as ended. The auth gate then unmounts the page, goes to the login
      // screen and drops the other cached queries: the next user must not see them. Clearing
      // them here, while the page is still mounted, would refetch them with the ended session.
      await queryClient.cancelQueries();
      // Stale at once, so the login screen re-checks the session (e.g. signed in in another tab).
      queryClient.setQueryData<Me | null>(queryKeys.me, null, { updatedAt: 0 });
    },
  });
}

// --- household ----------------------------------------------------------------------

export function useHousehold() {
  return useQuery({
    queryKey: queryKeys.household,
    queryFn: () => unwrap(api.GET("/api/household")),
  });
}

export function useUpdateHousehold() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: HouseholdUpdate) => unwrap(api.PATCH("/api/household", { body })),
    onSuccess: (household) => {
      queryClient.setQueryData(queryKeys.household, household);
      void queryClient.invalidateQueries({ queryKey: queryKeys.me });
    },
  });
}

// --- people -------------------------------------------------------------------------

// --- export and import (#43) -------------------------------------------------------

/** Fetches the household export; `download` hands it to the browser as a file. */
export function useExportHousehold(download: (blob: Blob, filename: string) => void) {
  return useMutation({
    mutationFn: async () => {
      const request = api.GET("/api/household/export", { parseAs: "blob" });
      const blob = await unwrap(request);
      const header = (await request).response.headers.get("content-disposition") ?? "";
      const filename = /filename="([^"]+)"/.exec(header)?.[1] ?? "fireplan-household.json";
      download(blob as unknown as Blob, filename);
      return filename;
    },
  });
}

export function useImportHousehold() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (file: { name: string; blob: Blob }) =>
      unwrap(
        api.POST("/api/household/import", {
          // The generated type says `string` for the binary field; FormData carries the Blob.
          body: { file: "" },
          bodySerializer: () => {
            const form = new FormData();
            form.append("file", file.blob, file.name);
            return form;
          },
        }),
      ),
    // Everything in the household changed.
    onSuccess: () => queryClient.invalidateQueries(),
  });
}

export function usePeople() {
  return useQuery({
    queryKey: queryKeys.people,
    queryFn: () => unwrap(api.GET("/api/people")),
  });
}

export function useCreatePerson() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: PersonCreate) => unwrap(api.POST("/api/people", { body })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.people }),
  });
}

export function useUpdatePerson() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: PersonUpdate & { id: string }) =>
      unwrap(api.PATCH("/api/people/{person_id}", { params: { path: { person_id: id } }, body })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.people }),
  });
}

export function useDeletePerson() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/api/people/{person_id}", { params: { path: { person_id: id } } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.people }),
  });
}

// --- members ------------------------------------------------------------------------

export function useMembers() {
  return useQuery({
    queryKey: queryKeys.members,
    queryFn: () => unwrap(api.GET("/api/members")),
  });
}

export function useUpdateMember() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: { id: string; role?: UserRole; is_active?: boolean }) =>
      unwrap(api.PATCH("/api/members/{member_id}", { params: { path: { member_id: id } }, body })),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.members });
      void queryClient.invalidateQueries({ queryKey: queryKeys.me });
    },
  });
}

// --- invitations (admin only) -------------------------------------------------------

export function useInvitations(enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.invitations,
    queryFn: () => unwrap(api.GET("/api/invitations")),
    enabled,
  });
}

export function useCreateInvitation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (email: string) => unwrap(api.POST("/api/invitations", { body: { email } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.invitations }),
  });
}

export function useDeleteInvitation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE("/api/invitations/{invitation_id}", {
          params: { path: { invitation_id: id } },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.invitations }),
  });
}
