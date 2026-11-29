import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api/client";

export type Insight = {
  id: string;
  kind: "social" | "competitors";
  subject_id: string | null;
  content: {
    summary: string;
    insights: { title: string; detail: string; action: string }[];
  };
  model: string;
  created_at: string;
};

/** The newest AI insight at `path` (null when none was generated yet). */
export function useInsight(path: string) {
  return useQuery({
    queryKey: ["insight", path],
    queryFn: () => apiFetch<Insight | null>(path),
  });
}

export function useGenerateInsight(path: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiFetch<Insight>(path, { method: "POST" }),
    onSuccess: (insight) => qc.setQueryData(["insight", path], insight),
  });
}
