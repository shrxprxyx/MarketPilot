import { useInfiniteQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api/client";

export type AuditEntry = {
  id: string;
  actor_id: string | null;
  action: string;
  entity: string;
  entity_id: string | null;
  meta: Record<string, unknown> | null;
  ip: string | null;
  created_at: string;
};

type AuditPage = { items: AuditEntry[]; next_cursor: string | null };

// The API matches both filters exactly; an empty string means "any".
export type AuditFilters = { action: string; entity: string };

// Admin-only on the API; pass enabled=false for any other role.
export function useAuditLog(filters: AuditFilters, enabled: boolean) {
  return useInfiniteQuery({
    queryKey: ["audit-log", filters],
    queryFn: ({ pageParam }) => {
      const query = new URLSearchParams({ limit: "50" });
      if (pageParam) query.set("cursor", pageParam);
      if (filters.action) query.set("action", filters.action);
      if (filters.entity) query.set("entity", filters.entity);
      return apiFetch<AuditPage>(`/audit-log?${query}`);
    },
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
    enabled,
  });
}
