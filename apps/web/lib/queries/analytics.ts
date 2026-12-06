import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api/client";
import type { Period } from "@/lib/analytics";

export type Workload = { cards: number; hours: number; todo: number; doing: number; review: number };

/** One assignee; `user_id` null is the row for unassigned cards. */
export type MemberRow = {
  user_id: string | null;
  email: string | null;
  completed: number;
  on_time_rate: number | null;
  median_cycle_hours: number | null;
  p90_cycle_hours: number | null;
  workload: Workload;
};

export type ClientRow = {
  client_id: string;
  name: string;
  completed: number;
  open: number;
  workload: Workload;
};

export type TeamAnalytics = { members: MemberRow[]; clients: ClientRow[]; timezone: string };

export function useTeamAnalytics(period: Period, clientId?: string) {
  const params = new URLSearchParams({ from: period.from, to: period.to });
  if (clientId) params.set("client_id", clientId);
  return useQuery({
    queryKey: ["analytics", "team", period, clientId ?? null],
    queryFn: () => apiFetch<TeamAnalytics>(`/analytics/team?${params}`),
  });
}
