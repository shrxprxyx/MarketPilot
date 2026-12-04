import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api/client";

export type AppNotification = {
  id: string;
  type: "task_assigned" | "mentioned" | "task_due" | "comment_on_my_task";
  body: string;
  task_id: string | null;
  read_at: string | null;
  created_at: string;
};

export const POLL_MS = 60_000;

/** The badge number. While the stream is delivering nothing needs asking; when it is not, the
 * bell falls back to asking once a minute. */
export function useUnreadCount(streamLive: boolean) {
  return useQuery({
    queryKey: ["notifications", "count"],
    queryFn: async () => (await apiFetch<{ count: number }>("/notifications/unread-count")).count,
    refetchInterval: streamLive ? false : POLL_MS,
  });
}

/** The newest notices, read when the popover opens. */
export function useNotifications(enabled: boolean) {
  return useQuery({
    queryKey: ["notifications", "list"],
    enabled,
    queryFn: async () =>
      (await apiFetch<{ items: AppNotification[] }>("/notifications?limit=20")).items,
  });
}

function useRefresh() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: ["notifications"] });
}

export function useMarkRead() {
  const refresh = useRefresh();
  return useMutation({
    mutationFn: (id: string) => apiFetch<AppNotification>(`/notifications/${id}/read`, { method: "POST" }),
    onSuccess: refresh,
  });
}

export function useMarkAllRead() {
  const refresh = useRefresh();
  return useMutation({
    mutationFn: () => apiFetch<void>("/notifications/read-all", { method: "POST" }),
    onSuccess: refresh,
  });
}
