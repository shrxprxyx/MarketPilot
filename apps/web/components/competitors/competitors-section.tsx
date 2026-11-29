"use client";

import { useState } from "react";
import { FormError } from "@/components/auth/auth-card";
import { InsightsPanel } from "@/components/insights/insights-panel";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/problem";
import { useSession } from "@/lib/auth/session-store";
import {
  isRunning,
  MAX_COMPETITORS,
  useAddCompetitor,
  useAnalyseCompetitor,
  useCompetitors,
  useDeleteCompetitor,
  useGap,
  type Competitor,
  type CompetitorSummary,
} from "@/lib/queries/competitors";
import type { JobProgress } from "@/lib/queries/job-streams";

const message = (e: unknown) =>
  e instanceof ApiError ? e.detail : "Something went wrong. Please try again.";

function Chips({ terms }: { terms: string[] }) {
  if (!terms.length) return <p className="text-sm text-muted-foreground">None</p>;
  return (
    <ul className="flex flex-wrap gap-1.5">
      {terms.map((t) => (
        <li key={t} className="rounded-full border px-2.5 py-0.5 text-xs">
          {t}
        </li>
      ))}
    </ul>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="text-lg font-semibold">{value}</p>
    </div>
  );
}

function Results({ summary }: { summary: CompetitorSummary }) {
  const speed =
    summary.pagespeed.status === "done"
      ? (strategy: string) =>
          summary.pagespeed.status === "done"
            ? summary.pagespeed.results.find((r) => r.strategy === strategy)?.score
            : null
      : null;
  const { signals, cadence, sitemap } = summary;
  return (
    <div className="flex flex-col gap-4">
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
        <Stat label="Pages sampled" value={String(summary.pages_crawled)} />
        <Stat label="Sitemap URLs" value={sitemap.present ? sitemap.urls.toLocaleString() : "None"} />
        <Stat
          label="Changed in 30 days"
          value={cadence.dated_urls ? String(cadence.last_30d) : "–"}
        />
        <Stat
          label="Per month"
          value={cadence.per_month == null ? "–" : String(cadence.per_month)}
        />
        <Stat label="Mobile speed" value={speed?.("mobile")?.toString() ?? "–"} />
        <Stat label="Desktop speed" value={speed?.("desktop")?.toString() ?? "–"} />
        <Stat label="Pages with title" value={`${signals.title_pct}%`} />
        <Stat label="With description" value={`${signals.description_pct}%`} />
      </div>
      <p className="text-xs text-muted-foreground">
        Structured data on {signals.structured_data_pct}% of pages · Open Graph on{" "}
        {signals.open_graph_pct}% · {signals.https ? "HTTPS" : "No HTTPS"} ·{" "}
        {signals.images_missing_alt} images without alt text
        {cadence.latest ? ` · Latest sitemap change ${cadence.latest}` : ""}
        {summary.pagespeed.status === "skipped" ? " · Page speed not measured (no API key)" : ""}
      </p>
      <div>
        <h4 className="mb-1 text-sm font-medium">Top keywords</h4>
        <Chips terms={summary.keywords.map((k) => k.term)} />
      </div>
      <div>
        <h4 className="mb-1 text-sm font-medium">Top topics</h4>
        <Chips terms={summary.topics.map((k) => k.term)} />
      </div>
    </div>
  );
}

function Progress({ progress, message: text }: Partial<JobProgress>) {
  return (
    <div className="flex flex-col gap-1.5">
      <div
        role="progressbar"
        aria-label="Analysis progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={progress ?? 0}
        className="h-1 w-full overflow-hidden rounded-full bg-white/10"
      >
        <div className="h-full bg-emerald-400" style={{ width: `${progress ?? 0}%` }} />
      </div>
      <p aria-live="polite" className="text-xs text-muted-foreground">
        {text ?? "Waiting to start"}
      </p>
    </div>
  );
}

function Gap({ clientId }: { clientId: string }) {
  const { data, isLoading, error } = useGap(clientId, true);
  if (isLoading) return <Skeleton className="h-16 w-full" />;
  if (error || !data)
    return <p className="text-sm text-muted-foreground">{message(error)}</p>;
  return (
    <div className="flex flex-col gap-4">
      <div>
        <h4 className="mb-1 text-sm font-medium">Keywords competitors use that you don&apos;t</h4>
        <Chips terms={data.shared_keywords.map((k) => k.term)} />
      </div>
      <div>
        <h4 className="mb-1 text-sm font-medium">Topics competitors cover that you don&apos;t</h4>
        <Chips terms={data.shared_topics.map((k) => k.term)} />
      </div>
    </div>
  );
}

export function CompetitorsSection({ clientId }: { clientId: string }) {
  const role = useSession((s) => s.me?.role);
  const canWrite = role === "admin" || role === "manager";
  const { data, isLoading, isError, progress } = useCompetitors(clientId);
  const add = useAddCompetitor(clientId);
  const remove = useDeleteCompetitor(clientId);
  const analyse = useAnalyseCompetitor(clientId);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [error, setError] = useState<string | null>(null);

  const competitors = data ?? [];
  const full = competitors.length >= MAX_COMPETITORS;
  const anyAnalysed = competitors.some((c) => c.latest?.status === "succeeded");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await add.mutateAsync({ name: name.trim(), url: url.trim() });
      setName("");
      setUrl("");
    } catch (err) {
      setError(message(err));
    }
  }

  async function run(c: Competitor) {
    setError(null);
    try {
      await analyse.mutateAsync(c.id);
    } catch (err) {
      setError(message(err));
    }
  }

  return (
    <section className="flex max-w-4xl flex-col gap-8">
      <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
        Add up to {MAX_COMPETITORS} competitors. Each analysis reads their site&apos;s on-page
        signals, sitemap, page speed, keywords and topics, then shows what they cover that this
        client doesn&apos;t.
      </p>

      {canWrite && (
        <form onSubmit={submit} className="flex flex-col gap-3">
          <div className="flex flex-wrap gap-2">
            <Input
              aria-label="Competitor name"
              placeholder="Name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="h-11 w-48"
            />
            <Input
              aria-label="Competitor website"
              placeholder="https://competitor.com"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              className="h-11 w-72"
            />
            <Button
              type="submit"
              className="h-11 cursor-pointer px-4"
              disabled={!name.trim() || !url.trim() || add.isPending || full}
            >
              Add competitor
            </Button>
          </div>
          {full && (
            <p className="text-xs text-muted-foreground">
              {MAX_COMPETITORS} of {MAX_COMPETITORS} competitors added. Remove one to add another.
            </p>
          )}
          <FormError message={error} />
        </form>
      )}

      {isLoading ? (
        <Skeleton className="h-24 w-full" />
      ) : isError ? (
        <p className="text-sm text-muted-foreground">Couldn&apos;t load competitors. Try again later.</p>
      ) : !competitors.length ? (
        <p className="border-y py-10 text-sm text-muted-foreground">No competitors yet</p>
      ) : (
        <>
          {competitors.map((c) => (
            <article key={c.id} className="flex flex-col gap-4 rounded-lg border p-4">
              <header className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="font-medium">{c.name}</h3>
                  <p className="text-xs text-muted-foreground">{c.url}</p>
                </div>
                {canWrite && (
                  <div className="flex gap-2">
                    <Button
                      variant="outline"
                      className="cursor-pointer"
                      disabled={analyse.isPending || isRunning(c.latest)}
                      onClick={() => run(c)}
                    >
                      {isRunning(c.latest) ? "Analysing…" : c.latest ? "Analyse again" : "Analyse"}
                    </Button>
                    <Button
                      variant="ghost"
                      className="cursor-pointer text-destructive"
                      disabled={remove.isPending}
                      onClick={() => remove.mutate(c.id)}
                    >
                      Remove
                    </Button>
                  </div>
                )}
              </header>
              {isRunning(c.latest) ? (
                <Progress {...progress[c.id]} />
              ) : c.latest?.status === "succeeded" && c.latest.summary ? (
                <Results summary={c.latest.summary} />
              ) : c.latest ? (
                <FormError
                  message={
                    c.latest.status === "cancelled"
                      ? "The analysis was cancelled."
                      : (c.latest.error ?? "The analysis failed.")
                  }
                />
              ) : (
                <p className="text-sm text-muted-foreground">Not analysed yet</p>
              )}
            </article>
          ))}
          {anyAnalysed && (
            <div className="flex flex-col gap-3 border-t pt-6">
              <h3 className="font-medium">Gap analysis</h3>
              <Gap clientId={clientId} />
              <InsightsPanel path={`/clients/${clientId}/competitors/insights`} />
            </div>
          )}
        </>
      )}
    </section>
  );
}
