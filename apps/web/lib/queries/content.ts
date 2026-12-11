import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { apiFetch, apiFetchText } from "@/lib/api/client";
import { newKey, waitForJob, type GenerationProgress } from "@/lib/api/job-wait";
import { ApiError } from "@/lib/api/problem";
import type { StrategySource } from "@/lib/queries/strategies";

export type ContentType = "blog" | "social";
export type SocialPlatform = "linkedin" | "facebook" | "instagram" | "x";
export type ContentStatus = "draft" | "review" | "approved" | "published";

export const SOCIAL_PLATFORMS: SocialPlatform[] = ["linkedin", "facebook", "instagram", "x"];
export const PLATFORM_LABELS: Record<SocialPlatform, string> = {
  linkedin: "LinkedIn",
  facebook: "Facebook",
  instagram: "Instagram",
  x: "X",
};

export type ContentSummary = {
  id: string;
  client_id: string;
  calendar_item_id: string | null;
  strategy_id: string | null;
  type: ContentType;
  platform: SocialPlatform | null;
  title: string;
  status: ContentStatus;
  target_keyword: string;
  seo_score: number | null;
  voice_score: number | null;
  created_by: string | null;
  created_at: string;
};

export type ContentVariation = {
  id: string;
  label: string;
  body: string;
  meta: Record<string, unknown>;
  is_selected: boolean;
  result_notes: string | null;
};

/** What WordPress answered when the piece was sent there (apps/api/app/content/publishing.py). */
export type Publication = {
  destination: "wordpress";
  mode: "draft" | "publish";
  status: string; // what WordPress made of it: publish, draft, pending, future
  post_id: number;
  link: string;
  edit_url: string;
  warnings: string[];
  at: string;
};

export type ContentDetail = ContentSummary & {
  outline: Record<string, unknown> | null;
  published_url: string | null;
  published_at: string | null;
  publication: Publication | null;
  approved_by: string | null;
  approved_at: string | null;
  sources: StrategySource[];
  warnings: string[];
  provider: string;
  model_used: string;
  tokens_in: number;
  tokens_out: number;
  cost_usd: string | null; // null = no price known for the model
  variations: ContentVariation[];
};

/** "" means any. */
export type ContentFilters = { status: ContentStatus | ""; type: ContentType | "" };

const PAGE = 20;

export function useContentList(clientId: string, filters: ContentFilters) {
  return useInfiniteQuery({
    queryKey: ["content", clientId, filters],
    queryFn: ({ pageParam }) => {
      const query = new URLSearchParams({ limit: String(PAGE) });
      if (pageParam) query.set("cursor", pageParam);
      if (filters.status) query.set("status", filters.status);
      if (filters.type) query.set("type", filters.type);
      return apiFetch<{ items: ContentSummary[]; next_cursor: string | null }>(
        `/clients/${clientId}/content?${query}`,
      );
    },
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
  });
}

export function useContent(contentId: string | null) {
  return useQuery({
    queryKey: ["content-detail", contentId],
    queryFn: () => apiFetch<ContentDetail>(`/content/${contentId}`),
    enabled: contentId !== null,
  });
}

/** A free-form request, or a calendar item, which supplies its own type, topic and keyword. */
export type ContentRequest =
  | { calendar_item_id: string }
  | {
      type: ContentType;
      platform?: SocialPlatform;
      topic: string;
      target_keyword: string;
      notes?: string;
    };

// Idempotency keys of requests whose answer never arrived, by request. Kept outside the
// component so that leaving the tab and trying again still counts as the same request.
const pendingKeys = new Map<string, string>();

/**
 * Starts a content job and resolves with the new piece once the job has finished. When it is
 * written from a calendar item, pass that item's strategy: the item becomes `drafted`.
 */
export function useGenerateContent(clientId: string, strategyId?: string) {
  const qc = useQueryClient();
  const [progress, setProgress] = useState<GenerationProgress | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const mutation = useMutation({
    mutationFn: async (request: ContentRequest) => {
      const id = `${clientId}:${JSON.stringify(request)}`;
      const key = pendingKeys.get(id) ?? newKey();
      pendingKeys.set(id, key);
      // Retrying after a lost response reuses the key, so the API returns the job it already
      // queued instead of calling the model again.
      const started = await apiFetch<{ job_id: string }>(`/clients/${clientId}/content`, {
        method: "POST",
        headers: { "Idempotency-Key": key },
        body: JSON.stringify(request),
      });
      pendingKeys.delete(id); // the job exists; a later click is a new generation
      setProgress({ progress: 0, message: "Queued" });
      setJobId(started.job_id);
      const job = await waitForJob(started.job_id, setProgress);
      if (job.status === "cancelled") {
        throw new ApiError(499, "Cancelled", "Writing was cancelled. Nothing was saved.");
      }
      const contentId = job.result_ref?.content_id;
      if (job.status !== "succeeded" || typeof contentId !== "string") {
        const detail = job.error ?? "The content was not written.";
        // Setup problems (no model, budget reached) are fixed in AI models.
        throw new ApiError(/AI models/.test(detail) ? 409 : 502, "Content failed", detail);
      }
      return apiFetch<ContentDetail>(`/content/${contentId}`);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["content", clientId] });
      if (strategyId) qc.invalidateQueries({ queryKey: ["strategy-calendar", strategyId] });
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

export type ContentPatch = Partial<{
  title: string;
  body: string;
  target_keyword: string;
  meta_description: string;
}>;
export type ContentAction = "submit" | "request-changes" | "approve" | "publish";

/** What every change to a piece does afterwards: show the answer and refresh what depends on it. */
function useAfterChange(contentId: string, clientId: string) {
  const qc = useQueryClient();
  return (piece: ContentDetail) => {
    qc.setQueryData(["content-detail", contentId], piece);
    qc.invalidateQueries({ queryKey: ["content", clientId] });
    qc.invalidateQueries({ queryKey: ["content-preview", contentId] });
  };
}

/** Edits the title, keyword or text. Authors edit their own drafts, managers anything unpublished. */
export function useUpdateContent(contentId: string, clientId: string) {
  const after = useAfterChange(contentId, clientId);
  return useMutation({
    mutationFn: (patch: ContentPatch) =>
      apiFetch<ContentDetail>(`/content/${contentId}`, {
        method: "PATCH",
        body: JSON.stringify(patch),
      }),
    onSuccess: after,
  });
}

/** Moves the piece through review; the API enforces who may take each step and in what order. */
export function useContentAction(contentId: string, clientId: string) {
  const after = useAfterChange(contentId, clientId);
  return useMutation({
    mutationFn: ({ action, published_url }: { action: ContentAction; published_url?: string }) =>
      apiFetch<ContentDetail>(`/content/${contentId}/${action}`, {
        method: "POST",
        ...(published_url && { body: JSON.stringify({ published_url }) }),
      }),
    onSuccess: after,
  });
}

export type WordPressPublish = { mode: "draft" | "publish"; category_ids: number[] };

/** Sends an approved blog post to the connected WordPress site, as a draft or live. Asking again
 * rewrites the same post, so a retry after a failure never makes a second one. */
export function usePublishToWordPress(contentId: string, clientId: string) {
  const after = useAfterChange(contentId, clientId);
  return useMutation({
    mutationFn: (request: WordPressPublish) =>
      apiFetch<ContentDetail>(`/content/${contentId}/publish`, {
        method: "POST",
        body: JSON.stringify({ destination: "wordpress", ...request }),
      }),
    onSuccess: after,
  });
}

/**
 * The saved text as the API's sanitised HTML page, for a preview. Generated text is never
 * turned into HTML in the browser: the page comes from the same allow-listed renderer as the
 * HTML export, and is shown in a sandboxed frame.
 */
export function useContentPreview(contentId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["content-preview", contentId],
    queryFn: async () => (await apiFetchText(`/content/${contentId}/export?format=html`)).text,
    enabled,
  });
}

export type SeoCheck = { name: string; weight: number; earned: number; reason: string };
export type LinkSuggestion = { url: string; title: string; reason: string };
export type SeoAnalysis = {
  score: number;
  checks: SeoCheck[];
  titles: string[];
  meta_descriptions: string[];
  internal_links: LinkSuggestion[];
  note: string | null; // why the title and meta description proposals are missing, if they are
};

/**
 * Scores the text again and asks for suggestions. The API saves the report with the piece, so the
 * screen reads it from the piece after this: refresh the piece, not a copy of the answer.
 */
export function useSeoAnalysis(contentId: string, clientId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiFetch<SeoAnalysis>(`/content/${contentId}/seo-analysis`, { method: "POST" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["content-detail", contentId] });
      qc.invalidateQueries({ queryKey: ["content", clientId] });
    },
  });
}

/** Writes `count` more versions of the text; `note` says why there are fewer than asked for. */
export function useCreateVariations(contentId: string, clientId: string) {
  const after = useAfterChange(contentId, clientId);
  return useMutation({
    mutationFn: (count: number) =>
      apiFetch<{ content: ContentDetail; note: string | null }>(`/content/${contentId}/variations`, {
        method: "POST",
        body: JSON.stringify({ count }),
      }),
    onSuccess: ({ content }) => after(content),
  });
}

/** Makes one variation the piece's text; the old winner is unmarked by the API in the same step. */
export function useSelectWinner(contentId: string, clientId: string) {
  const after = useAfterChange(contentId, clientId);
  return useMutation({
    mutationFn: (label: string) =>
      apiFetch<ContentDetail>(`/content/${contentId}/variations/${label}/select`, { method: "POST" }),
    onSuccess: after,
  });
}

/** How a variation did, typed in by hand. An empty note clears it. */
export function useRecordResults(contentId: string, clientId: string) {
  const after = useAfterChange(contentId, clientId);
  return useMutation({
    mutationFn: ({ label, result_notes }: { label: string; result_notes: string | null }) =>
      apiFetch<ContentDetail>(`/content/${contentId}/variations/${label}`, {
        method: "PATCH",
        body: JSON.stringify({ result_notes }),
      }),
    onSuccess: after,
  });
}
