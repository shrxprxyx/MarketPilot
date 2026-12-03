"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";
import { Field, FormError } from "@/components/auth/auth-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { ContentDetailView, STATUS_LABEL } from "@/components/content/content-detail";
import { ApiError } from "@/lib/api/problem";
import {
  PLATFORM_LABELS,
  SOCIAL_PLATFORMS,
  useContentList,
  useGenerateContent,
  type ContentFilters,
  type ContentStatus,
  type ContentSummary,
  type ContentType,
  type SocialPlatform,
} from "@/lib/queries/content";

const LABEL = "font-mono text-[11px] uppercase tracking-[0.14em] text-muted-foreground";
const STATUSES: ContentStatus[] = ["draft", "review", "approved", "published"];

// Mirrors GenerateIn in apps/api/app/api/v1/content.py.
const schema = z
  .object({
    type: z.enum(["blog", "social"]),
    platform: z.enum(["linkedin", "facebook", "instagram", "x"]).or(z.literal("")),
    topic: z.string().trim().min(1, "Say what it is about").max(300, "Topic is too long"),
    target_keyword: z.string().trim().min(1, "Add a target keyword").max(120, "Keyword is too long"),
    notes: z.string().trim().max(2000, "Notes are too long"),
  })
  .refine((v) => v.type === "blog" || v.platform !== "", {
    path: ["platform"],
    message: "Choose a platform",
  });
type Values = z.infer<typeof schema>;
const DEFAULTS: Values = { type: "social", platform: "linkedin", topic: "", target_keyword: "", notes: "" };

function Generate({ clientId }: { clientId: string }) {
  const generate = useGenerateContent(clientId);
  const [error, setError] = useState<{ status: number; detail: string } | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const {
    register,
    handleSubmit,
    control,
    reset,
    formState: { errors },
  } = useForm<Values>({ resolver: zodResolver(schema), defaultValues: DEFAULTS });
  const type = useWatch({ control, name: "type" });

  async function submit(values: Values) {
    setError(null);
    setCancelling(false);
    try {
      await generate.mutateAsync(
        values.type === "blog"
          ? {
              type: "blog",
              topic: values.topic,
              target_keyword: values.target_keyword,
              ...(values.notes && { notes: values.notes }),
            }
          : {
              type: "social",
              platform: values.platform as SocialPlatform,
              topic: values.topic,
              target_keyword: values.target_keyword,
              ...(values.notes && { notes: values.notes }),
            },
      );
      toast.success("Draft ready");
      reset({ ...DEFAULTS, type: values.type, platform: values.platform });
    } catch (e) {
      setError(
        e instanceof ApiError
          ? { status: e.status, detail: e.detail }
          : { status: 0, detail: "Something went wrong. Please try again." },
      );
    }
  }

  async function stop() {
    setCancelling(true);
    try {
      await generate.cancel();
    } catch {
      setCancelling(false); // the job may have just finished; its own result shows next
    }
  }

  return (
    <form
      noValidate
      onSubmit={handleSubmit(submit)}
      aria-label="Write new content"
      className="flex max-w-2xl flex-col gap-4"
    >
      <div className="grid grid-cols-2 gap-4">
        <div className="flex flex-col gap-2">
          <Label htmlFor="content-type" className={LABEL}>
            Type
          </Label>
          <Select id="content-type" className="h-11" {...register("type")}>
            <option value="social">Social post</option>
            <option value="blog">Blog post</option>
          </Select>
        </div>
        {type === "social" && (
          <div className="flex flex-col gap-2">
            <Label htmlFor="content-platform" className={LABEL}>
              Platform
            </Label>
            <Select
              id="content-platform"
              className="h-11"
              aria-invalid={errors.platform ? true : undefined}
              {...register("platform")}
            >
              {SOCIAL_PLATFORMS.map((p) => (
                <option key={p} value={p}>
                  {PLATFORM_LABELS[p]}
                </option>
              ))}
            </Select>
            {errors.platform && (
              <p className="text-sm text-destructive">{errors.platform.message}</p>
            )}
          </div>
        )}
      </div>
      <Field id="content-topic" label="Topic" error={errors.topic?.message} {...register("topic")} />
      <Field
        id="content-keyword"
        label="Target keyword"
        error={errors.target_keyword?.message}
        {...register("target_keyword")}
      />
      <div className="flex flex-col gap-2">
        <Label htmlFor="content-notes" className={LABEL}>
          Notes (optional)
        </Label>
        <Textarea id="content-notes" rows={3} {...register("notes")} />
        {errors.notes && <p className="text-sm text-destructive">{errors.notes.message}</p>}
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" className="h-11 px-4" disabled={generate.isPending}>
          {generate.isPending ? "Writing…" : "Write it"}
        </Button>
        {generate.isPending && (
          <Button
            type="button"
            variant="outline"
            className="h-11 px-4"
            disabled={cancelling}
            onClick={stop}
          >
            {cancelling ? "Cancelling…" : "Cancel"}
          </Button>
        )}
      </div>
      <div role="status" className="text-sm text-muted-foreground">
        {generate.isPending &&
          (generate.progress
            ? `${generate.progress.message ?? "Working"} (${generate.progress.progress}%)`
            : "Writing your draft. A blog post can take up to a minute.")}
      </div>
      {error && (
        <div className="flex flex-col gap-2">
          <FormError message={error.detail} />
          {error.status === 409 && (
            <Link
              href="/settings/ai"
              className="w-fit text-sm underline underline-offset-4 hover:text-foreground"
            >
              Open AI models
            </Link>
          )}
        </div>
      )}
    </form>
  );
}

const kindOf = (c: ContentSummary) =>
  c.type === "blog" ? "Blog post" : `${PLATFORM_LABELS[c.platform ?? "x"]} post`;

function List({ clientId, onOpen }: { clientId: string; onOpen: (id: string) => void }) {
  const [filters, setFilters] = useState<ContentFilters>({ status: "", type: "" });
  const list = useContentList(clientId, filters);
  const items = list.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <section aria-labelledby="content-list-heading" className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <h3 id="content-list-heading" className={LABEL}>
          Content
        </h3>
        <div className="flex gap-3">
          <Select
            aria-label="Filter by status"
            className="h-10 w-auto"
            value={filters.status}
            onChange={(e) => setFilters({ ...filters, status: e.target.value as ContentStatus | "" })}
          >
            <option value="">Any status</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {STATUS_LABEL[s]}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Filter by type"
            className="h-10 w-auto"
            value={filters.type}
            onChange={(e) => setFilters({ ...filters, type: e.target.value as ContentType | "" })}
          >
            <option value="">Any type</option>
            <option value="blog">Blog posts</option>
            <option value="social">Social posts</option>
          </Select>
        </div>
      </div>
      {list.isLoading ? (
        <Skeleton data-testid="content-skeleton" className="h-32 w-full" />
      ) : list.isError ? (
        <p className="text-sm text-muted-foreground">Couldn&apos;t load the content. Try again later.</p>
      ) : items.length === 0 ? (
        <p className="border-y py-10 text-sm text-muted-foreground">
          {filters.status || filters.type ? "Nothing matches those filters" : "No content yet"}
        </p>
      ) : (
        <>
          <ul className="divide-y border-y">
            {items.map((c) => (
              <li key={c.id} className="flex flex-col gap-1 py-3 text-sm">
                <button
                  type="button"
                  className="w-fit cursor-pointer text-left font-medium underline-offset-4 hover:underline"
                  onClick={() => onOpen(c.id)}
                >
                  {c.title}
                </button>
                <span className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                  <Badge variant="outline">{kindOf(c)}</Badge>
                  <Badge variant={c.status === "approved" || c.status === "published" ? "default" : "secondary"}>
                    {STATUS_LABEL[c.status]}
                  </Badge>
                  <span>keyword: {c.target_keyword}</span>
                  <time dateTime={c.created_at}>{new Date(c.created_at).toLocaleDateString()}</time>
                  {c.seo_score !== null && <span>SEO {c.seo_score}</span>}
                  {c.voice_score !== null && <span>Voice {c.voice_score}</span>}
                </span>
              </li>
            ))}
          </ul>
          {list.hasNextPage && (
            <Button
              variant="outline"
              className="w-fit"
              disabled={list.isFetchingNextPage}
              onClick={() => list.fetchNextPage()}
            >
              {list.isFetchingNextPage ? "Loading…" : "Load more"}
            </Button>
          )}
        </>
      )}
    </section>
  );
}

export function ContentSection({ clientId }: { clientId: string }) {
  // A piece named in the address (?piece=...) opens straight away, such as a draft just written.
  const [openId, setOpenId] = useState<string | null>(useSearchParams()?.get("piece") ?? null);
  if (openId) return <ContentDetailView contentId={openId} onBack={() => setOpenId(null)} />;
  return (
    <section className="flex max-w-4xl flex-col gap-10">
      <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
        Blog and social posts written by your own AI model in this client&apos;s brand voice, from
        the knowledge and facts you have on file. Everything starts as a draft for review.
      </p>
      <Generate clientId={clientId} />
      <List clientId={clientId} onOpen={setOpenId} />
    </section>
  );
}
