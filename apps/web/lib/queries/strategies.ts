import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { apiFetch } from "@/lib/api/client";
import { isFinished, watchJob, type JobEvent } from "@/lib/api/job-stream";
import { fetchAllPages } from "@/lib/api/pagination";
import { ApiError } from "@/lib/api/problem";

export type StrategyPlan = {
  summary: string;
  objectives: { title: string; kpis: { name: string; target: string }[] }[];
  channels: { name: string; rationale: string }[];
  risks: { risk: string; mitigation: string }[];
};

export type StrategySource = {
  chunk_id: string;
  document_id: string;
  document_title: string;
  source_type: string;
  excerpt: string;
};

export type Strategy = {
  id: string;
  client_id: string;
  month: string;
  version: number;
  status: string;
  plan: StrategyPlan;
  provider: string;
  model_used: string;
  sources: StrategySource[];
  // Figures in the plan that appear nowhere in the client details or knowledge sources.
  warnings: string[];
  tokens_in: number;
  tokens_out: number;
  cost_usd: string | null; // null = no price known for the model
  created_at: string;
  approved_by: string | null;
  approved_at: string | null;
};

export function useStrategies(clientId: string) {
  return useQuery({
    queryKey: ["strategies", clientId],
    queryFn: () => fetchAllPages<Strategy>(`/clients/${clientId}/strategies`),
  });
}

/** Approves a version; the API supersedes the month's previously approved one. */
export function useApproveStrategy(clientId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (strategyId: string) =>
      apiFetch<Strategy>(`/strategies/${strategyId}/approve`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["strategies", clientId] }),
  });
}

// Idempotency keys of requests whose answer never arrived, by client and month. Kept outside
// the component so that leaving the tab and trying again still counts as the same request.
const pendingKeys = new Map<string, string>();

// randomUUID exists only on https and localhost; the fallback covers plain http on a LAN.
const newKey = () =>
  globalThis.crypto?.randomUUID?.() ??
  `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;

const POLL_MS = 3000;

export type GenerationProgress = { progress: number; message: string | null };

/**
 * Resolves with the finished job. Follows it over SSE; the stream is not always available
 * (proxies, connection limits), so the job is also polled and whichever answers first wins.
 */
function waitForJob(jobId: string, onProgress: (p: GenerationProgress) => void): Promise<JobEvent> {
  return new Promise((resolve) => {
    let settled = false;
    let stop = () => {};
    const timer = setInterval(async () => {
      try {
        see(await apiFetch<JobEvent>(`/jobs/${jobId}`));
      } catch {
        /* keep trying; the stream or the next poll may get through */
      }
    }, POLL_MS);
    function see(event: JobEvent) {
      if (settled) return;
      onProgress({ progress: event.progress, message: event.message });
      if (!isFinished(event.status)) return;
      settled = true;
      clearInterval(timer);
      stop();
      resolve(event);
    }
    stop = watchJob(jobId, { onEvent: see, onDisconnect: () => {} });
  });
}

/** Starts a strategy job and resolves with the new version once the job has finished. */
export function useGenerateStrategy(clientId: string) {
  const qc = useQueryClient();
  const [progress, setProgress] = useState<GenerationProgress | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const mutation = useMutation({
    mutationFn: async (v: { month: string }) => {
      const request = `${clientId}:${v.month}`;
      const key = pendingKeys.get(request) ?? newKey();
      pendingKeys.set(request, key);
      // Retrying after a lost response reuses the key, so the API returns the job it already
      // queued instead of calling the model again.
      const started = await apiFetch<{ job_id: string }>(`/clients/${clientId}/strategies`, {
        method: "POST",
        headers: { "Idempotency-Key": key },
        body: JSON.stringify(v),
      });
      pendingKeys.delete(request); // the job exists; a later click is a new generation
      setProgress({ progress: 0, message: "Queued" });
      setJobId(started.job_id);
      const job = await waitForJob(started.job_id, setProgress);
      if (job.status === "cancelled") {
        throw new ApiError(499, "Cancelled", "Generation was cancelled. No strategy was saved.");
      }
      const id = job.result_ref?.strategy_id;
      if (job.status !== "succeeded" || typeof id !== "string") {
        const detail = job.error ?? "The strategy was not generated.";
        // Setup problems (no model, budget reached) are fixed in AI models.
        throw new ApiError(/AI models/.test(detail) ? 409 : 502, "Strategy failed", detail);
      }
      return apiFetch<Strategy>(`/strategies/${id}`);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["strategies", clientId] });
    },
    onSettled: () => {
      setProgress(null);
      setJobId(null);
      qc.invalidateQueries({ queryKey: ["budget"] }); // the calls made change this month's spend
    },
  });
  // The job stops at its next checkpoint; calls already made stay in the usage log.
  const cancel = () =>
    jobId ? apiFetch(`/jobs/${jobId}`, { method: "DELETE" }) : Promise.resolve(null);
  return { ...mutation, progress, cancel };
}
