import { apiFetch } from "@/lib/api/client";
import { isFinished, watchJob, type JobEvent } from "@/lib/api/job-stream";

// Following a background job from the browser, and the idempotency keys of the requests that
// start one. Used by every screen that generates something with a model.

// randomUUID exists only on https and localhost; the fallback covers plain http on a LAN.
export const newKey = () =>
  globalThis.crypto?.randomUUID?.() ??
  `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;

const POLL_MS = 3000;

export type GenerationProgress = { progress: number; message: string | null };

/**
 * Resolves with the finished job. Follows it over SSE; the stream is not always available
 * (proxies, connection limits), so the job is also polled and whichever answers first wins.
 */
export function waitForJob(jobId: string, onProgress: (p: GenerationProgress) => void): Promise<JobEvent> {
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
