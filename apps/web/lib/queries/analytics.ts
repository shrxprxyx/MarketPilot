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

export type BurndownPoint = {
  day: string; // YYYY-MM-DD
  remaining_cards: number;
  remaining_hours: number;
  ideal_cards: number;
};

export type Progress = {
  client_id: string;
  month: string;
  strategy_id: string;
  strategy_status: string;
  cards: number;
  by_status: Record<"todo" | "doing" | "review" | "done", number>;
  completion_percent: number | null;
  completion_hours_percent: number | null;
  burndown: BurndownPoint[];
};

const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/;

/** A 404 means the client has no strategy with cards that month: an answer, not a failure. */
export function useProgress(clientId: string, month: string) {
  return useQuery({
    queryKey: ["analytics", "progress", clientId, month],
    queryFn: () => apiFetch<Progress>(`/analytics/progress?client_id=${clientId}&month=${month}`),
    enabled: Boolean(clientId) && MONTH.test(month),
    retry: false,
  });
}
