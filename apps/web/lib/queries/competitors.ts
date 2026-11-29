import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api/client";
import { useJobStreams, type JobProgress } from "@/lib/queries/job-streams";
import type { PageSpeedSummary } from "@/lib/queries/audits";

export const MAX_COMPETITORS = 5;

type Term = { term: string; score: number };

export type CompetitorSummary = {
  pages_crawled: number;
  truncated: boolean;
  signals: {
    pages: number;
    https: boolean;
    title_pct: number;
    description_pct: number;
    single_h1_pct: number;
    structured_data_pct: number;
    open_graph_pct: number;
    images_missing_alt: number;
  };
  sitemap: { present: boolean; urls: number };
  cadence: {
    dated_urls: number;
    latest: string | null;
    last_30d: number;
    last_90d: number;
    per_month: number | null;
  };
  keywords: Term[];
  topics: Term[];
  pagespeed: PageSpeedSummary;
};

export type CompetitorAnalysis = {
  id: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  summary: CompetitorSummary | null;
  error: string | null;
  created_at: string;
  finished_at: string | null;
  job_id: string | null;
};

export type Competitor = {
  id: string;
  client_id: string;
  name: string;
  url: string;
  created_at: string;
  latest: CompetitorAnalysis | null;
};

export type Gap = {
  competitors: { name: string; keywords: string[]; topics: string[] }[];
  shared_keywords: { term: string; competitors: number }[];
  shared_topics: { term: string; competitors: number }[];
};

export const isRunning = (a: CompetitorAnalysis | null) =>
  a?.status === "queued" || a?.status === "running";

const POLL_MS = 3000;

export function useCompetitors(clientId: string) {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: ["competitors", clientId],
    queryFn: () => apiFetch<Competitor[]>(`/clients/${clientId}/competitors`),
    refetchInterval: (q) => (q.state.data?.some((c) => isRunning(c.latest)) ? POLL_MS : false),
  });
  const running = (query.data ?? []).filter((c) => isRunning(c.latest) && c.latest?.job_id);
  const progress: Record<string, JobProgress> = useJobStreams(
    running.map((c) => ({ id: c.id, job_id: c.latest!.job_id! })),
    () => {
      qc.invalidateQueries({ queryKey: ["competitors", clientId] });
      qc.invalidateQueries({ queryKey: ["competitor-gap", clientId] });
    },
  );
  return { ...query, progress };
}

export function useAddCompetitor(clientId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { name: string; url: string }) =>
      apiFetch<Competitor>(`/clients/${clientId}/competitors`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["competitors", clientId] }),
  });
}

export function useDeleteCompetitor(clientId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => apiFetch<void>(`/competitors/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["competitors", clientId] });
      qc.invalidateQueries({ queryKey: ["competitor-gap", clientId] });
    },
  });
}

export function useAnalyseCompetitor(clientId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      apiFetch<CompetitorAnalysis>(`/competitors/${id}/analyses`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["competitors", clientId] }),
  });
}

export function useGap(clientId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["competitor-gap", clientId],
    queryFn: () => apiFetch<Gap>(`/clients/${clientId}/competitors/gap`),
    enabled,
    retry: false, // a 409 means "not ready yet", not a failure worth retrying
  });
}
