"use client";

import { useState } from "react";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { ProgressCard } from "@/components/analytics/progress-card";
import {
  hours,
  percent,
  periodProblem,
  presetPeriod,
  type Period,
  type PeriodPreset,
} from "@/lib/analytics";
import { useSession } from "@/lib/auth/session-store";
import { useClients } from "@/lib/queries/clients";
import { useTeamAnalytics, type MemberRow } from "@/lib/queries/analytics";

const PRESETS: { value: PeriodPreset; label: string }[] = [
  { value: "this-month", label: "This month" },
  { value: "last-month", label: "Last month" },
  { value: "last-90", label: "Last 90 days" },
  { value: "custom", label: "Custom" },
];

const who = (m: MemberRow) => m.email ?? "Unassigned";

function WorkloadBars({ rows }: { rows: MemberRow[] }) {
  const busiest = Math.max(1, ...rows.map((m) => m.workload.cards));
  const open = rows.filter((m) => m.workload.cards > 0);
  if (open.length === 0) return <p className="text-sm text-muted-foreground">No open cards.</p>;
  return (
    <ul className="flex flex-col gap-3">
      {open.map((m) => (
        <li key={m.user_id ?? "none"} className="grid grid-cols-[minmax(0,10rem)_1fr] items-center gap-3">
          <span className="truncate text-sm">{who(m)}</span>
          <div className="flex items-center gap-3">
            <div aria-hidden className="h-2.5 flex-1 rounded-full bg-muted">
              <div
                className="h-full rounded-full bg-primary"
                style={{ width: `${(m.workload.cards / busiest) * 100}%` }}
              />
            </div>
            <span className="w-40 shrink-0 text-right text-xs text-muted-foreground">
              {m.workload.cards} {m.workload.cards === 1 ? "card" : "cards"} · {hours(m.workload.hours)}
            </span>
          </div>
        </li>
      ))}
    </ul>
  );
}

const th = "px-3 py-2 text-left font-mono text-[11px] font-normal uppercase tracking-[0.14em] text-muted-foreground";
const td = "px-3 py-3 text-sm tabular-nums";

export function AnalyticsPage() {
  const role = useSession((s) => s.me?.role);
  const [preset, setPreset] = useState<PeriodPreset>("this-month");
  const [custom, setCustom] = useState<Period>(presetPeriod("last-90", new Date()));
  const [clientId, setClientId] = useState("");
  const [month, setMonth] = useState(() => new Date().toISOString().slice(0, 7));
  const clients = useClients(100);

  const problem = preset === "custom" ? periodProblem(custom) : null;
  const period = preset === "custom" ? custom : presetPeriod(preset, new Date());
  const team = useTeamAnalytics(period, clientId || undefined);

  if (!role) return null;
  const ownOnly = role === "member";
  const members = team.data?.members ?? [];

  return (
    <div className="flex flex-col gap-8">
      <header>
        <p className="mb-4 font-mono text-[11px] uppercase tracking-[0.18em] text-muted-foreground">
          Workspace
        </p>
        <h1 className="font-heading text-4xl font-semibold leading-tight tracking-tight">Analytics</h1>
        <p className="mt-3 max-w-2xl text-sm leading-6 text-muted-foreground">
          {ownOnly
            ? "Your completed cards and open workload."
            : "What the team finished, how often it was on time, and who is carrying what."}{" "}
          Days are counted in UTC.
        </p>
      </header>

      <div className="grid items-end gap-4 sm:grid-cols-2 lg:max-w-3xl lg:grid-cols-4">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="period">Period</Label>
          <Select id="period" value={preset} onChange={(e) => setPreset(e.target.value as PeriodPreset)}>
            {PRESETS.map((p) => (
              <option key={p.value} value={p.value}>
                {p.label}
              </option>
            ))}
          </Select>
        </div>
        {preset === "custom" && (
          <>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="period-from">From</Label>
              <Input
                id="period-from"
                type="date"
                value={custom.from}
                onChange={(e) => setCustom({ ...custom, from: e.target.value })}
              />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="period-to">To</Label>
              <Input
                id="period-to"
                type="date"
                value={custom.to}
                onChange={(e) => setCustom({ ...custom, to: e.target.value })}
              />
            </div>
          </>
        )}
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="analytics-client">Client</Label>
          <Select id="analytics-client" value={clientId} onChange={(e) => setClientId(e.target.value)}>
            <option value="">All clients</option>
            {(clients.data?.items ?? []).map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
        </div>
      </div>
      {problem && (
        <p role="alert" className="text-sm text-destructive">
          {problem}
        </p>
      )}

      {problem ? null : team.isLoading ? (
        <Skeleton data-testid="analytics-skeleton" className="h-64 w-full" />
      ) : team.isError ? (
        <p className="text-sm text-muted-foreground">Couldn&apos;t load the analytics.</p>
      ) : (
        <>
          <section aria-labelledby="team-heading" className="flex flex-col gap-3">
            <h2 id="team-heading" className="font-heading text-xl font-semibold">
              {ownOnly ? "Your numbers" : "Team"}
            </h2>
            {members.length === 0 ? (
              <p className="border-y py-6 text-sm text-muted-foreground">
                Nothing completed or open in this period.
              </p>
            ) : (
              <div className="overflow-x-auto" role="region" aria-label="Team numbers" tabIndex={0}>
                <table className="w-full min-w-[34rem] border-collapse">
                  <caption className="sr-only">Completed cards per person for the period</caption>
                  <thead>
                    <tr className="border-b">
                      <th scope="col" className={th}>Person</th>
                      <th scope="col" className={th}>Completed</th>
                      <th scope="col" className={th}>On time</th>
                      <th scope="col" className={th}>Median cycle</th>
                      <th scope="col" className={th}>P90 cycle</th>
                    </tr>
                  </thead>
                  <tbody>
                    {members.map((m) => (
                      <tr key={m.user_id ?? "none"} className="border-b">
                        <th scope="row" className="px-3 py-3 text-left text-sm font-normal">{who(m)}</th>
                        <td className={td}>{m.completed}</td>
                        <td className={td}>{percent(m.on_time_rate)}</td>
                        <td className={td}>{hours(m.median_cycle_hours)}</td>
                        <td className={td}>{hours(m.p90_cycle_hours)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section aria-labelledby="workload-heading" className="flex flex-col gap-3">
            <h2 id="workload-heading" className="font-heading text-xl font-semibold">
              Open workload
            </h2>
            <WorkloadBars rows={members} />
          </section>

          {!ownOnly && (
            <section aria-labelledby="clients-heading" className="flex flex-col gap-3">
              <h2 id="clients-heading" className="font-heading text-xl font-semibold">
                Clients
              </h2>
              {(team.data?.clients ?? []).length === 0 ? (
                <p className="border-y py-6 text-sm text-muted-foreground">No client activity.</p>
              ) : (
                <div className="overflow-x-auto" role="region" aria-label="Client numbers" tabIndex={0}>
                  <table className="w-full min-w-[24rem] border-collapse">
                    <caption className="sr-only">Completed and open cards per client</caption>
                    <thead>
                      <tr className="border-b">
                        <th scope="col" className={th}>Client</th>
                        <th scope="col" className={th}>Completed</th>
                        <th scope="col" className={th}>Open</th>
                        <th scope="col" className={th}>Open hours</th>
                      </tr>
                    </thead>
                    <tbody>
                      {team.data?.clients.map((c) => (
                        <tr key={c.client_id} className="border-b">
                          <th scope="row" className="px-3 py-3 text-left text-sm font-normal">{c.name}</th>
                          <td className={td}>{c.completed}</td>
                          <td className={td}>{c.open}</td>
                          <td className={td}>{hours(c.workload.hours)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}

          <section aria-labelledby="progress-heading" className="flex flex-col gap-3">
            <div className="flex flex-wrap items-end justify-between gap-4">
              <h2 id="progress-heading" className="font-heading text-xl font-semibold">
                Strategy progress
              </h2>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="progress-month">Month</Label>
                <Input
                  id="progress-month"
                  type="month"
                  value={month}
                  onChange={(e) => setMonth(e.target.value)}
                />
              </div>
            </div>
            {clientId ? (
              <ProgressCard clientId={clientId} month={month} />
            ) : (
              <p className="border-y py-6 text-sm text-muted-foreground">
                Pick a client above to see how its strategy for this month is going.
              </p>
            )}
          </section>

          <p className="text-xs text-muted-foreground">
            A card moved back out of Done loses its completion date, so earlier history is not
            counted as done.
          </p>
        </>
      )}
    </div>
  );
}
