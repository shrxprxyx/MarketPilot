import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api/client";
import type { Role } from "@/lib/auth/session-store";

export type Priority = "p1" | "p2" | "p3" | "p4";

export type StrategyTask = {
  id: string;
  strategy_id: string;
  position: number;
  title: string;
  description: string;
  priority: Priority;
  effort_hours: number;
  suggested_role: Role;
  due_date: string; // YYYY-MM-DD, inside the strategy's month
  depends_on: string[]; // ids of the earlier tasks this one waits for
};

export type TaskPatch = Partial<
  Pick<StrategyTask, "title" | "description" | "priority" | "effort_hours" | "suggested_role" | "due_date">
>;

export function useStrategyTasks(strategyId: string) {
  return useQuery({
    queryKey: ["strategy-tasks", strategyId],
    queryFn: async () =>
      (await apiFetch<{ items: StrategyTask[] }>(`/strategies/${strategyId}/tasks`)).items,
  });
}

/** Admins and managers fix a generated task; the API refuses it on a superseded version. */
export function useUpdateTask(strategyId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: TaskPatch }) =>
      apiFetch<StrategyTask>(`/strategy-tasks/${id}`, {
        method: "PATCH",
        body: JSON.stringify(patch),
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["strategy-tasks", strategyId] }),
  });
}

export const CHANNELS = ["blog", "linkedin", "facebook", "instagram", "x", "email"] as const;
export type CalendarChannel = (typeof CHANNELS)[number];
export const ITEM_STATUSES = ["planned", "drafted", "published"] as const;
export type ItemStatus = (typeof ITEM_STATUSES)[number];

export type CalendarItem = {
  id: string;
  strategy_id: string;
  position: number;
  publish_date: string; // YYYY-MM-DD, inside the strategy's month
  channel: CalendarChannel;
  format: string;
  topic: string;
  target_keyword: string;
  call_to_action: string;
  funnel_stage: string;
  status: ItemStatus;
};

export type CalendarPatch = Partial<
  Pick<CalendarItem, "publish_date" | "channel" | "topic" | "status">
>;

export function useStrategyCalendar(strategyId: string) {
  return useQuery({
    queryKey: ["strategy-calendar", strategyId],
    queryFn: async () =>
      (await apiFetch<{ items: CalendarItem[] }>(`/strategies/${strategyId}/calendar`)).items,
  });
}

/**
 * Moves an item or changes its channel, topic or status; refused on a superseded version.
 * The calendar shows the change at once and goes back to what the server has if it refuses,
 * so a dragged item lands on its new day without waiting for the answer.
 */
export function useUpdateCalendarItem(strategyId: string) {
  const qc = useQueryClient();
  const key = ["strategy-calendar", strategyId];
  return useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: CalendarPatch }) =>
      apiFetch<CalendarItem>(`/calendar-items/${id}`, {
        method: "PATCH",
        body: JSON.stringify(patch),
      }),
    onMutate: async ({ id, patch }) => {
      await qc.cancelQueries({ queryKey: key });
      const previous = qc.getQueryData<CalendarItem[]>(key);
      qc.setQueryData<CalendarItem[]>(key, (items) =>
        items?.map((item) => (item.id === id ? { ...item, ...patch } : item)),
      );
      return { previous };
    },
    onError: (_error, _vars, context) => {
      if (context?.previous) qc.setQueryData(key, context.previous);
    },
    onSettled: () => qc.invalidateQueries({ queryKey: key }),
  });
}
