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
