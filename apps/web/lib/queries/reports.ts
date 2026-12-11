import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { apiFetch } from "@/lib/api/client";
import { newKey, waitForJob, type GenerationProgress } from "@/lib/api/job-wait";
import { ApiError } from "@/lib/api/problem";
import type { ReportInsights, Snapshot } from "@/lib/reports-snapshot";

/** The sections a report can hold, in the order the report shows them. */
export const REPORT_SECTIONS = [
  { value: "summary", label: "Executive summary" },
  { value: "audit", label: "Audit score trend" },
  { value: "traffic", label: "Traffic" },
  { value: "search", label: "Search performance" },
  { value: "social", label: "Social" },
  { value: "content", label: "Content" },
  { value: "tasks", label: "Tasks completed" },
  { value: "next_month", label: "Next month plan" },
] as const;
export type ReportSection = (typeof REPORT_SECTIONS)[number]["value"];

export type ReportStatus = "queued" | "building" | "ready" | "failed";

export type ReportSummary = {
  id: string;
  client_id: string;
  period_start: string; // YYYY-MM-DD
  period_end: string;
  status: ReportStatus;
  sections: ReportSection[];
  job_id: string | null;
  created_by: string | null;
  created_at: string;
};

const PAGE = 20;

export function useReports(clientId: string) {
  return useInfiniteQuery({
    queryKey: ["reports", clientId],
    queryFn: ({ pageParam }) => {
      const query = new URLSearchParams({ limit: String(PAGE) });
      if (pageParam) query.set("cursor", pageParam);
      return apiFetch<{ items: ReportSummary[]; next_cursor: string | null }>(
        `/clients/${clientId}/reports?${query}`,
      );
    },
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
  });
}

export type ReportDetail = ReportSummary & {
  data: Partial<Snapshot>;
  insights: ReportInsights | null;
  pdf_size: number | null;
  share_expires_at: string | null;
};

/** One report with its snapshot. A report still being built is asked for again until it is done. */
export function useReport(reportId: string | null) {
  return useQuery({
    queryKey: ["report", reportId],
    queryFn: () => apiFetch<ReportDetail>(`/reports/${reportId}`),
    enabled: reportId !== null,
    refetchInterval: (query) =>
      query.state.data && ["queued", "building"].includes(query.state.data.status) ? 3000 : false,
  });
}

export type ReportRequest = { month: string; sections: ReportSection[] };

// Idempotency keys of requests whose answer never arrived, by request, so that trying again
// after a lost response returns the report already queued instead of making a second one.
const pendingKeys = new Map<string, string>();

/** Starts a report and resolves with its id once the build has finished. */
export function useGenerateReport(clientId: string) {
  const qc = useQueryClient();
  const [progress, setProgress] = useState<GenerationProgress | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const mutation = useMutation({
    mutationFn: async (request: ReportRequest) => {
      const id = `${clientId}:${JSON.stringify(request)}`;
      const key = pendingKeys.get(id) ?? newKey();
      pendingKeys.set(id, key);
      const started = await apiFetch<{ job_id: string; report_id: string }>(
        `/clients/${clientId}/reports`,
        { method: "POST", headers: { "Idempotency-Key": key }, body: JSON.stringify(request) },
      );
      pendingKeys.delete(id); // the job exists; a later click is a new report
      qc.invalidateQueries({ queryKey: ["reports", clientId] }); // show it as queued at once
      setProgress({ progress: 0, message: "Queued" });
      setJobId(started.job_id);
      const job = await waitForJob(started.job_id, setProgress);
      if (job.status === "cancelled") {
        throw new ApiError(499, "Cancelled", "The report was cancelled. Nothing was saved.");
      }
      if (job.status !== "succeeded") {
        throw new ApiError(502, "Report failed", job.error ?? "The report was not built.");
      }
      return started.report_id;
    },
    onSettled: () => {
      setProgress(null);
      setJobId(null);
      qc.invalidateQueries({ queryKey: ["reports", clientId] });
    },
  });
  const cancel = () =>
    jobId ? apiFetch(`/jobs/${jobId}`, { method: "DELETE" }) : Promise.resolve(null);
  return { ...mutation, progress, cancel };
}

/** A new share link. The address is in this answer only: the API keeps a hash of it. */
export function useShareReport(reportId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (expiresInDays: number) =>
      apiFetch<{ url: string; expires_at: string }>(`/reports/${reportId}/share`, {
        method: "POST",
        body: JSON.stringify({ expires_in_days: expiresInDays }),
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["report", reportId] }),
  });
}

export function useRevokeShare(reportId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiFetch(`/reports/${reportId}/share`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["report", reportId] }),
  });
}

export function useDeleteReport(clientId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (reportId: string) => apiFetch(`/reports/${reportId}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["reports", clientId] }),
  });
}
