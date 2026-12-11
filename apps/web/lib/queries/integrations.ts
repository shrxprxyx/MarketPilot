import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api/client";
import type { Integration } from "@/lib/integrations";

/** Every connection of the agency, Google included. Admins and managers only (the API refuses a member). */
export function useIntegrations(enabled = true) {
  return useQuery({
    queryKey: ["integrations"],
    queryFn: () => apiFetch<Integration[]>("/integrations"),
    enabled,
  });
}

export type WordPressCategory = { id: number; name: string };

/** The categories of the connected site, for choosing where a post goes. */
export function useWordPressCategories(enabled: boolean) {
  return useQuery({
    queryKey: ["wordpress-categories"],
    queryFn: () => apiFetch<WordPressCategory[]>("/integrations/wordpress/categories"),
    enabled,
    retry: false,
    staleTime: 60_000,
  });
}

export function useConnectIntegration() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ provider, credentials }: { provider: string; credentials: object }) =>
      apiFetch<Integration>(`/integrations/${provider}`, {
        method: "POST",
        body: JSON.stringify(credentials),
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["integrations"] }),
  });
}

/** Asks the provider again; the answer is the connection with its new status. */
export function useTestIntegration() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (provider: string) =>
      apiFetch<Integration>(`/integrations/${provider}/test`, { method: "POST" }),
    onSettled: () => qc.invalidateQueries({ queryKey: ["integrations"] }),
  });
}

export function useDisconnectIntegration() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (provider: string) => apiFetch(`/integrations/${provider}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["integrations"] }),
  });
}
