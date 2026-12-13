import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api/client";
import { applyMove, type DropTarget } from "@/lib/board";
import type { Role } from "@/lib/auth/session-store";
import type { Priority } from "@/lib/queries/strategy-items";

export const TASK_STATUSES = ["todo", "doing", "review", "done"] as const;
export type TaskStatus = (typeof TASK_STATUSES)[number];

/** Where a card was sent in another tool (the API keeps one link per tool). */
export type TaskLink = { provider: "trello" | "asana"; external_url: string };

/** A card on the Kanban board (not a strategy task, which is the plan it may come from). */
export type BoardTask = {
  id: string;
  client_id: string;
  strategy_id: string | null;
  strategy_task_id: string | null;
  title: string;
  description: string;
  status: TaskStatus;
  priority: Priority;
  assignee_id: string | null;
  due_date: string | null; // YYYY-MM-DD
  effort_hours: number | null;
  position: number;
  version: number;
  started_at: string | null;
  completed_at: string | null;
  created_by: string | null;
  created_at: string;
  updated_at: string;
  links: TaskLink[];
};

export type BoardFilters = { client_id?: string; assignee_id?: string; priority?: Priority };

/** The board shows up to this many cards; `more` tells the page to ask for a narrower filter. */
export const BOARD_LIMIT = 200;

export type BoardData = { items: BoardTask[]; more: boolean };

const boardKey = (filters: BoardFilters) => ["board", filters] as const;

/** Marks a card change in flight, so the live board does not talk over it. */
export const BOARD_MUTATION = ["board-update"] as const;

export function useBoardTasks(filters: BoardFilters) {
  return useQuery({
    queryKey: boardKey(filters),
    queryFn: async (): Promise<BoardData> => {
      const params = new URLSearchParams({ limit: String(BOARD_LIMIT) });
      for (const [key, value] of Object.entries(filters)) if (value) params.set(key, value);
      const page = await apiFetch<{ items: BoardTask[]; next_cursor: string | null }>(
        `/tasks?${params}`,
      );
      return { items: page.items, more: page.next_cursor !== null };
    },
  });
}

export type Assignee = { user_id: string; email: string; role: Role };

/** Every role can read who a card may go to; the member list itself is admin-only. */
export function useAssignees() {
  return useQuery({
    queryKey: ["board", "assignees"],
    queryFn: async () => (await apiFetch<{ items: Assignee[] }>("/tasks/assignees")).items,
  });
}

export type CardPatch = {
  title?: string;
  description?: string;
  status?: TaskStatus;
  priority?: Priority;
  assignee_id?: string | null;
  due_date?: string | null;
  effort_hours?: number | null;
  client_id?: string;
  after_id?: string | null;
};

/**
 * Changes a card. Every change sends the version the page read (decision D1): if someone else
 * changed the card first the API answers 409 and the board reloads to show theirs. A move is
 * shown at once and goes back if the API refuses it.
 */
export function useUpdateBoardTask(filters: BoardFilters) {
  const qc = useQueryClient();
  const key = boardKey(filters);
  return useMutation({
    mutationKey: BOARD_MUTATION,
    mutationFn: ({ task, patch }: { task: BoardTask; patch: CardPatch; move?: DropTarget }) =>
      apiFetch<BoardTask>(`/tasks/${task.id}`, {
        method: "PATCH",
        body: JSON.stringify({ version: task.version, ...patch }),
      }),
    onMutate: async ({ task, move }) => {
      if (!move) return { previous: undefined };
      await qc.cancelQueries({ queryKey: key });
      const previous = qc.getQueryData<BoardData>(key);
      qc.setQueryData<BoardData>(key, (data) =>
        data && { ...data, items: applyMove(data.items, task.id, move) },
      );
      return { previous };
    },
    onError: (_error, _vars, context) => {
      if (context?.previous) qc.setQueryData(key, context.previous);
    },
    onSettled: () => qc.invalidateQueries({ queryKey: ["board"] }),
  });
}

export type NewCard = {
  client_id: string;
  title: string;
  description?: string;
  priority?: Priority;
  assignee_id?: string | null;
  due_date?: string | null;
  effort_hours?: number | null;
};

export function useCreateBoardTask() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: NewCard) =>
      apiFetch<BoardTask>("/tasks", { method: "POST", body: JSON.stringify(body) }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["board"] }),
  });
}

export function useDeleteBoardTask() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => apiFetch<void>(`/tasks/${id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["board"] }),
  });
}

/** FR-STR-05: puts a strategy's tasks on the board. Repeating it only adds what is missing. */
export function usePushTasks(strategyId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () =>
      apiFetch<{ created: number; skipped: number }>(`/strategies/${strategyId}/push-tasks`, {
        method: "POST",
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["board"] }),
  });
}
