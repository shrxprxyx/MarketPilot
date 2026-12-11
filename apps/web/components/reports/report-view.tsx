"use client";

import { ArrowDown, ArrowUp, Minus } from "lucide-react";
import { BarPairs, LineChart } from "@/components/reports/charts";
import { Insights } from "@/components/reports/insights";
import { ReportActions } from "@/components/reports/report-actions";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { useSession } from "@/lib/auth/session-store";
import { useReport } from "@/lib/queries/reports";
import {
  describeChange,
  formatValue,
  type Delta,
  type Kind,
  type ReportInsights,
  type Snapshot,
} from "@/lib/reports-snapshot";

type Metric = { key: string; label: string; kind?: Kind; lowerIsBetter?: boolean };

const H2 = "font-heading text-xl font-semibold";

function ChangeLine({ delta, kind, lowerIsBetter }: { delta: Delta; kind: Kind; lowerIsBetter?: boolean }) {
  const change = describeChange(delta, kind, lowerIsBetter);
  const Icon = change.direction === "up" ? ArrowUp : change.direction === "down" ? ArrowDown : Minus;
  const tone =
    change.good === true ? "text-emerald-500" : change.good === false ? "text-destructive" : "text-muted-foreground";
  return (
    <span className="inline-flex items-center gap-1.5">
      <Icon aria-hidden className={`size-4 shrink-0 ${tone}`} />
      <span>{change.text}</span>
    </span>
  );
}

/** One row per metric: a card on a phone, a line on a wider screen. The same text either way. */
function MetricList({ rows, deltas }: { rows: Metric[]; deltas: Record<string, Delta> }) {
  const shown = rows.filter((r) => deltas[r.key]);
  return (
    <ul className="divide-y border-y">
      {shown.map((r) => {
        const d = deltas[r.key];
        const kind = r.kind ?? "count";
        return (
          <li key={r.key} className="grid grid-cols-2 gap-x-4 gap-y-1 py-3 text-sm sm:grid-cols-[1fr_8rem_1fr]">
            <span className="font-medium">{r.label}</span>
            <span className="text-right tabular-nums sm:text-left">{formatValue(d.current, kind)}</span>
            <span className="col-span-2 text-muted-foreground sm:col-span-1">
              <ChangeLine delta={d} kind={kind} lowerIsBetter={r.lowerIsBetter} />
            </span>
          </li>
        );
      })}
    </ul>
  );
}

const barRows = (rows: Metric[], deltas: Record<string, Delta>) =>
  rows.filter((r) => deltas[r.key]).map((r) => ({
    label: r.label, current: deltas[r.key].current, previous: deltas[r.key].previous,
  }));

const TRAFFIC: Metric[] = [
  { key: "sessions", label: "Sessions" },
  { key: "users", label: "Users" },
  { key: "conversions", label: "Key events" },
];
const SEARCH: Metric[] = [
  { key: "clicks", label: "Clicks" },
  { key: "impressions", label: "Impressions" },
  { key: "ctr", label: "Click-through rate", kind: "rate" },
  { key: "position", label: "Average position", lowerIsBetter: true },
];
const SOCIAL: Metric[] = [
  { key: "followers", label: "Followers" },
  { key: "posts", label: "Posts" },
  { key: "impressions", label: "Impressions" },
  { key: "reach", label: "Reach" },
  { key: "engagements", label: "Engagements" },
  { key: "engagement_rate", label: "Engagement rate", kind: "rate" },
];
const CONTENT: Metric[] = [
  { key: "created", label: "Created" },
  { key: "approved", label: "Approved" },
  { key: "published", label: "Published" },
];

function Section({ id, title, children }: { id: string; title: string; children: React.ReactNode }) {
  return (
    <section aria-labelledby={`report-${id}`} className="flex flex-col gap-4">
      <h2 id={`report-${id}`} className={H2}>{title}</h2>
      {children}
    </section>
  );
}

function Partial({ show, what }: { show: boolean; what: string }) {
  return show ? (
    <p className="text-sm text-muted-foreground">
      {what} for this month is partial: the month is not over or Google has not caught up yet.
    </p>
  ) : null;
}

export function SnapshotView({
  data, insights,
}: { data: Partial<Snapshot>; insights?: ReportInsights | null }) {
  const tasks = data.tasks;
  return (
    <div className="flex flex-col gap-10">
      {(data.warnings ?? []).length > 0 && (
        <aside aria-label="Left out of this report" className="rounded-md border p-4 text-sm">
          <p className="mb-2 font-medium">Left out or incomplete</p>
          <ul className="list-disc pl-5 text-muted-foreground">
            {data.warnings!.map((w) => <li key={w}>{w}</li>)}
          </ul>
        </aside>
      )}

      {data.summary && (
        <Section id="summary" title="Executive summary">
          {data.summary.sentences.length === 0 ? (
            <p className="text-sm text-muted-foreground">Nothing to compare with last month.</p>
          ) : (
            <ul className="list-disc pl-5 text-sm leading-6">
              {data.summary.sentences.map((s) => <li key={s}>{s}</li>)}
            </ul>
          )}
        </Section>
      )}

      {insights && <Insights insights={insights} />}

      {data.audit && (
        <Section id="audit" title="Audit score trend">
          <LineChart
            label={`Audit score by month, latest ${data.audit.latest}`}
            points={data.audit.trend.map((p) => ({ label: p.month, value: p.score }))}
          />
          <ul className="divide-y border-y">
            <li className="grid grid-cols-2 gap-y-1 py-3 text-sm sm:grid-cols-[1fr_8rem_1fr]">
              <span className="font-medium">Latest score</span>
              <span className="text-right tabular-nums sm:text-left">{data.audit.latest}</span>
              <span className="col-span-2 text-muted-foreground sm:col-span-1">
                <ChangeLine delta={data.audit.delta} kind="score" />
              </span>
            </li>
            {data.audit.trend.map((p) => (
              <li key={p.month} className="flex justify-between py-2 text-sm">
                <span>{p.month}</span>
                <span className="tabular-nums">{p.score}</span>
              </li>
            ))}
          </ul>
        </Section>
      )}

      {data.traffic && (
        <Section id="traffic" title="Traffic">
          <Partial show={data.traffic.partial} what="Traffic" />
          <BarPairs label="Traffic this month against last month" rows={barRows(TRAFFIC, data.traffic.deltas)} />
          <MetricList rows={TRAFFIC} deltas={data.traffic.deltas} />
          {data.traffic.channels.length > 0 && (
            <div>
              <h3 className="mb-2 text-sm font-medium">Sessions by channel</h3>
              <ul className="text-sm">
                {data.traffic.channels.map((c) => (
                  <li key={c.channel} className="flex justify-between border-b py-1.5">
                    <span>{c.channel}</span>
                    <span className="tabular-nums">{formatValue(c.sessions, "count")}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </Section>
      )}

      {data.search && (
        <Section id="search" title="Search performance">
          <Partial show={data.search.partial} what="Search data" />
          <BarPairs
            label="Search clicks and impressions this month against last month"
            rows={barRows(SEARCH.slice(0, 2), data.search.deltas)}
          />
          <MetricList rows={SEARCH} deltas={data.search.deltas} />
          {data.search.top_queries.length > 0 && (
            <div>
              <h3 className="mb-2 text-sm font-medium">Top queries</h3>
              <ul className="text-sm">
                {data.search.top_queries.map((q) => (
                  <li key={q.query} className="flex justify-between gap-4 border-b py-1.5">
                    <span className="min-w-0 break-words">{q.query}</span>
                    <span className="shrink-0 tabular-nums">{formatValue(q.clicks, "count")} clicks</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </Section>
      )}

      {data.social && (
        <Section id="social" title="Social">
          {data.social.by_platform.map((a) => (
            <div key={`${a.platform}${a.handle}`} className="flex flex-col gap-3">
              <h3 className="text-sm font-medium capitalize">{a.platform} · {a.handle}</h3>
              <BarPairs
                label={`${a.platform} followers, posts and engagements this month against last month`}
                rows={barRows(SOCIAL.filter((m) => ["followers", "posts", "engagements"].includes(m.key)), a.metrics)}
              />
              <MetricList rows={SOCIAL} deltas={a.metrics} />
            </div>
          ))}
        </Section>
      )}

      {data.content && (
        <Section id="content" title="Content">
          <BarPairs label="Content created, approved and published against last month" rows={barRows(CONTENT, data.content.counts)} />
          <MetricList rows={CONTENT} deltas={data.content.counts} />
          {data.content.top_pieces.length > 0 && (
            <div>
              <h3 className="mb-2 text-sm font-medium">Top pieces</h3>
              <ul className="text-sm">
                {data.content.top_pieces.map((p) => (
                  <li key={p.title} className="flex flex-wrap justify-between gap-x-4 border-b py-1.5">
                    <span className="min-w-0 break-words">{p.title}</span>
                    <span className="text-muted-foreground">
                      {p.type} · {p.status} · SEO {p.seo_score ?? "n/a"} · voice {p.voice_score ?? "n/a"}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </Section>
      )}

      {tasks && (
        <Section id="tasks" title="Tasks completed">
          <MetricList
            rows={[
              { key: "completed", label: "Completed" },
              { key: "on_time_rate", label: "On time", kind: "share" },
              { key: "median_cycle_hours", label: "Median cycle time", kind: "hours", lowerIsBetter: true },
            ]}
            deltas={{
              completed: tasks.completed, on_time_rate: tasks.on_time_rate,
              median_cycle_hours: tasks.median_cycle_hours,
            }}
          />
          <p className="text-sm text-muted-foreground">
            By priority:{" "}
            {Object.entries(tasks.by_priority).map(([p, n]) => `${p.toUpperCase()} ${n}`).join(", ")}
          </p>
        </Section>
      )}

      {data.next_month && (
        <Section id="next" title={`Next month plan · ${data.next_month.month}`}>
          {data.next_month.strategy_status !== "approved" && (
            <Badge variant="outline" className="w-fit">Draft strategy</Badge>
          )}
          <p className="text-sm leading-6">{data.next_month.summary}</p>
          {data.next_month.objectives.length > 0 && (
            <ul className="list-disc pl-5 text-sm">
              {data.next_month.objectives.map((o) => <li key={o}>{o}</li>)}
            </ul>
          )}
          {data.next_month.upcoming_calendar_items.length > 0 && (
            <ul className="text-sm">
              {data.next_month.upcoming_calendar_items.map((i) => (
                <li key={`${i.date}${i.topic}`} className="flex flex-wrap gap-x-4 border-b py-1.5">
                  <span className="tabular-nums">{i.date}</span>
                  <span className="text-muted-foreground">{i.channel}</span>
                  <span className="min-w-0 break-words">{i.topic}</span>
                </li>
              ))}
            </ul>
          )}
        </Section>
      )}
    </div>
  );
}

export function ReportView({ reportId, onBack }: { reportId: string; onBack: () => void }) {
  const report = useReport(reportId);
  const role = useSession((s) => s.me?.role);
  const r = report.data;
  return (
    <div className="flex flex-col gap-8">
      <button
        type="button"
        onClick={onBack}
        className="w-fit cursor-pointer text-sm text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
      >
        Back to reports
      </button>
      {report.isLoading ? (
        <Skeleton data-testid="report-skeleton" className="h-64 w-full" />
      ) : report.isError || !r ? (
        <p className="text-sm text-muted-foreground">Couldn&apos;t load this report.</p>
      ) : r.status === "queued" || r.status === "building" ? (
        <p role="status" className="text-sm text-muted-foreground">This report is still being built.</p>
      ) : r.status === "failed" ? (
        <p className="text-sm text-muted-foreground">
          This report could not be built. Generate it again from the list.
        </p>
      ) : (
        <>
          <header>
            <p className="font-mono text-[11px] uppercase tracking-[0.18em] text-muted-foreground">
              Monthly report
            </p>
            <h2 className="font-heading text-3xl font-semibold tracking-tight">
              {r.data.client?.name} · {r.period_start.slice(0, 7)}
            </h2>
            <p className="mt-1 text-xs text-muted-foreground">
              Made {r.data.generated_at?.slice(0, 10)}. Compared with {r.data.period?.previous_start.slice(0, 7)}.
              The numbers are saved as they were then.
            </p>
          </header>
          <ReportActions report={r} canShare={role === "admin" || role === "manager"} />
          <SnapshotView data={r.data} insights={r.insights} />
        </>
      )}
    </div>
  );
}
