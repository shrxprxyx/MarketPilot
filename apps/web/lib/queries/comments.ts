import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api/client";

export type TaskComment = {
  id: string;
  task_id: string;
  author_id: string | null;
  body: string;
  mentions: string[];
  edited_at: string | null;
  created_at: string;
};

export const COMMENT_LIMIT = 100;

const key = (taskId: string) => ["comments", taskId] as const;

/** A card's thread, oldest first. `more` says there are comments past the first page. */
export function useComments(taskId: string) {
  return useQuery({
    queryKey: key(taskId),
    queryFn: async () => {
      const page = await apiFetch<{ items: TaskComment[]; next_cursor: string | null }>(
        `/tasks/${taskId}/comments?limit=${COMMENT_LIMIT}`,
      );
      return { items: page.items, more: page.next_cursor !== null };
    },
  });
}

export type CommentInput = { body: string; mentions: string[] };

export function usePostComment(taskId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: CommentInput) =>
      apiFetch<TaskComment>(`/tasks/${taskId}/comments`, {
        method: "POST",
        body: JSON.stringify(input),
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: key(taskId) }),
  });
}

export function useEditComment(taskId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...input }: CommentInput & { id: string }) =>
      apiFetch<TaskComment>(`/task-comments/${id}`, {
        method: "PATCH",
        body: JSON.stringify(input),
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: key(taskId) }),
  });
}

export function useDeleteComment(taskId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => apiFetch<void>(`/task-comments/${id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: key(taskId) }),
  });
}
