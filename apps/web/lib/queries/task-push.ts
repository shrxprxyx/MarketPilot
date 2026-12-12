import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { apiFetch } from "@/lib/api/client";
import { waitForJob, type GenerationProgress } from "@/lib/api/job-wait";
import { ApiError } from "@/lib/api/problem";

// Sending cards to Trello or Asana (FR-INT-02, FR-INT-03). Admins and managers only: the API
// refuses anyone else, so these are asked for only by screens that show them.

export type PushProvider = "trello" | "asana";

/** The most cards one request may send (the API refuses more). */
export const MAX_SEND = 50;

/** A board, list or project the agency can send cards to. */
export type PushChoice = { id: string; name: string };

export type CardResult = {
  task_id: string;
  status: "pushed" | "already" | "failed";
  external_url: string | null;
  error: string | null;
};

const pickerOptions = { retry: false, staleTime: 60_000 } as const;

export function useTrelloBoards(enabled: boolean) {
  return useQuery({
    queryKey: ["trello-boards"],
    queryFn: () => apiFetch<PushChoice[]>("/integrations/trello/boards"),
    enabled,
    ...pickerOptions,
  });
}

/** The lists of one board; nothing is asked until a board is chosen. */
export function useTrelloLists(boardId: string | null) {
  return useQuery({
    queryKey: ["trello-lists", boardId],
    queryFn: () => apiFetch<PushChoice[]>(`/integrations/trello/boards/${boardId}/lists`),
    enabled: boardId !== null,
    ...pickerOptions,
  });
}

export function useAsanaProjects(enabled: boolean) {
  return useQuery({
    queryKey: ["asana-projects"],
    queryFn: () => apiFetch<PushChoice[]>("/integrations/asana/projects"),
    enabled,
    ...pickerOptions,
  });
}

export type PushRequest = { provider: PushProvider; target: string; taskIds: string[] };

type Started = { job_id: string | null; results: CardResult[] | null };

/**
 * Sends cards and resolves with what happened to each one. A few cards are sent while the request
 * waits; more are sent by a job, which is followed until it ends. A card that failed is a result,
 * not an error: only a request that could not be made at all rejects.
 */
export function usePushCards() {
  const qc = useQueryClient();
  const [progress, setProgress] = useState<GenerationProgress | null>(null);
  const mutation = useMutation({
    mutationFn: async ({ provider, target, taskIds }: PushRequest): Promise<CardResult[]> => {
      const started = await apiFetch<Started>("/tasks/push", {
        method: "POST",
        body: JSON.stringify({ provider, target, task_ids: taskIds }),
      });
      if (started.results) return started.results;
      setProgress({ progress: 0, message: "Queued" });
      const job = await waitForJob(started.job_id!, setProgress);
      if (job.status === "cancelled") {
        throw new ApiError(499, "Cancelled", "Sending was cancelled. Cards already sent stay sent.");
      }
      const results = (job.result_ref as { results?: CardResult[] } | null)?.results;
      if (job.status !== "succeeded" || !results) {
        throw new ApiError(502, "Sending failed", job.error ?? "The cards were not sent.");
      }
      return results;
    },
    onSettled: () => {
      setProgress(null);
      qc.invalidateQueries({ queryKey: ["board"] }); // sent cards now carry a link
    },
  });
  return { ...mutation, progress };
}
