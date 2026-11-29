import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api/client";

export type GoogleStatus = {
  configured: boolean;
  connected: boolean;
  status: "connected" | "needs_reconnect" | null;
  email: string | null;
  connected_at: string | null;
  last_error: string | null;
};

export type GoogleLink = {
  ga4_property: string | null;
  ga4_name: string | null;
  gsc_site: string | null;
  fetched_at: string | null;
};

export type Properties = {
  ga4: { id: string; name: string }[];
  gsc: { url: string; permission: string }[];
  errors: { ga4?: string; gsc?: string };
};

type SearchRow = { clicks: number; impressions: number; ctr: number; position: number };

export type Analytics = {
  ga4: {
    totals: { sessions: number; users: number; conversions: number };
    channels: { channel: string; sessions: number }[];
    top_pages: { path: string; views: number }[];
  } | null;
  gsc: {
    totals: SearchRow;
    queries: (SearchRow & { query: string })[];
    pages: (SearchRow & { page: string })[];
  } | null;
  errors: { ga4?: string; gsc?: string };
  fetched_at: string | null;
};

export function useGoogleStatus() {
  return useQuery({
    queryKey: ["google-status"],
    queryFn: () => apiFetch<GoogleStatus>("/integrations/google"),
  });
}

/** Asks for the consent URL; the caller sends the browser there. */
export function useConnectGoogle(clientId: string) {
  return useMutation({
    mutationFn: () =>
      apiFetch<{ url: string }>(`/integrations/google/authorize?client_id=${clientId}`),
  });
}

export function useDisconnectGoogle() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiFetch<void>("/integrations/google", { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["google-status"] });
      qc.invalidateQueries({ queryKey: ["google-link"] });
      qc.invalidateQueries({ queryKey: ["google-analytics"] });
    },
  });
}

export function useGoogleProperties(enabled: boolean) {
  return useQuery({
    queryKey: ["google-properties"],
    queryFn: () => apiFetch<Properties>("/integrations/google/properties"),
    enabled,
    retry: false,
  });
}

export function useGoogleLink(clientId: string) {
  return useQuery({
    queryKey: ["google-link", clientId],
    queryFn: () => apiFetch<GoogleLink>(`/clients/${clientId}/google/link`),
  });
}

export function useSaveGoogleLink(clientId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: Partial<Omit<GoogleLink, "fetched_at">>) =>
      apiFetch<GoogleLink>(`/clients/${clientId}/google/link`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["google-link", clientId] });
      qc.invalidateQueries({ queryKey: ["google-analytics", clientId] });
    },
  });
}

export function useAnalytics(clientId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["google-analytics", clientId],
    queryFn: () => apiFetch<Analytics>(`/clients/${clientId}/analytics`),
    enabled,
    retry: false,
  });
}
