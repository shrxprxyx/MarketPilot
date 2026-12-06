"use client";

import { useState } from "react";
import { toast } from "sonner";
import { FormError } from "@/components/auth/auth-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ReportView } from "@/components/reports/report-view";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/problem";
import { useSession } from "@/lib/auth/session-store";
import {
  REPORT_SECTIONS,
  useDeleteReport,
  useGenerateReport,
  useReports,
  type ReportSection,
  type ReportStatus,
  type ReportSummary,
} from "@/lib/queries/reports";

const LABEL = "font-mono text-[11px] uppercase tracking-[0.14em] text-muted-foreground";
const STATUS_LABEL: Record<ReportStatus, string> = {
  queued: "Queued",
  building: "Building",
  ready: "Ready",
  failed: "Failed",
};
const ALL = REPORT_SECTIONS.map((s) => s.value);
const SECTION_LABEL = Object.fromEntries(REPORT_SECTIONS.map((s) => [s.value, s.label]));

/** The newest month a report can be made for: the current one (the API refuses later ones). */
const currentMonth = () => new Date().toISOString().slice(0, 7);

function NewReport({ clientId }: { clientId: string }) {
  const generate = useGenerateReport(clientId);
  const [month, setMonth] = useState(currentMonth);
  const [sections, setSections] = useState<ReportSection[]>(ALL);
  const [error, setError] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);

  const toggle = (value: ReportSection) =>
    setSections((now) => (now.includes(value) ? now.filter((s) => s !== value) : [...now, value]));

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setCancelling(false);
    if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(month)) return setError("Pick a month.");
    if (month > currentMonth()) return setError("That month has not begun yet.");
    if (sections.length === 0) return setError("Pick at least one section.");
    try {
      await generate.mutateAsync({ month, sections });
      toast.success("Report ready");
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Something went wrong. Please try again.");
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
    <form noValidate onSubmit={submit} aria-label="New report" className="flex max-w-2xl flex-col gap-4">
      <div className="flex flex-col gap-2 sm:max-w-xs">
        <Label htmlFor="report-month" className={LABEL}>
          Month
        </Label>
        <Input
          id="report-month"
          type="month"
          className="h-11"
          max={currentMonth()}
          value={month}
          onChange={(e) => setMonth(e.target.value)}
        />
      </div>
      <fieldset className="flex flex-col gap-2">
        <legend className={LABEL}>Sections</legend>
        <div className="grid gap-2 sm:grid-cols-2">
          {REPORT_SECTIONS.map((s) => (
            <label key={s.value} className="flex min-h-11 cursor-pointer items-center gap-3 text-sm">
              <input
                type="checkbox"
                className="size-4 cursor-pointer"
                checked={sections.includes(s.value)}
                onChange={() => toggle(s.value)}
              />
              {s.label}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" className="h-11 px-4" disabled={generate.isPending}>
          {generate.isPending ? "Building…" : "Generate report"}
        </Button>
        {generate.isPending && (
          <Button type="button" variant="outline" className="h-11 px-4" disabled={cancelling} onClick={stop}>
            {cancelling ? "Cancelling…" : "Cancel"}
          </Button>
        )}
      </div>
      <div role="status" className="text-sm text-muted-foreground">
        {generate.isPending &&
          (generate.progress
            ? `${generate.progress.message ?? "Working"} (${generate.progress.progress}%)`
            : "Building your report.")}
      </div>
      {error && <FormError message={error} />}
    </form>
  );
}

const monthOf = (r: ReportSummary) => r.period_start.slice(0, 7);

function Row({
  report, canDelete, clientId, onOpen,
}: {
  report: ReportSummary; canDelete: boolean; clientId: string; onOpen: (id: string) => void;
}) {
  const remove = useDeleteReport(clientId);
  const [confirming, setConfirming] = useState(false);
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b py-3">
      <div className="min-w-0 flex-1">
        <p className="font-medium">{monthOf(report)}</p>
        <p className="text-xs text-muted-foreground">
          {report.sections.map((s) => SECTION_LABEL[s] ?? s).join(", ")} · made{" "}
          {report.created_at.slice(0, 10)}
        </p>
      </div>
      <Badge variant={report.status === "failed" ? "destructive" : "outline"}>
        {STATUS_LABEL[report.status]}
      </Badge>
      {report.status === "ready" && (
        <Button variant="outline" className="h-9 px-3" aria-label={`Open the ${monthOf(report)} report`} onClick={() => onOpen(report.id)}>
          Open
        </Button>
      )}
      {canDelete &&
        (confirming ? (
          <div className="flex items-center gap-2">
            <Button
              variant="destructive"
              className="h-9 px-3"
              disabled={remove.isPending}
              onClick={() => remove.mutate(report.id, { onError: () => toast.error("Couldn't delete the report") })}
            >
              Confirm delete
            </Button>
            <Button variant="outline" className="h-9 px-3" onClick={() => setConfirming(false)}>
              Keep
            </Button>
          </div>
        ) : (
          <Button
            variant="outline"
            className="h-9 px-3"
            aria-label={`Delete the ${monthOf(report)} report`}
            onClick={() => setConfirming(true)}
          >
            Delete
          </Button>
        ))}
    </li>
  );
}

export function ReportsSection({ clientId }: { clientId: string }) {
  const role = useSession((s) => s.me?.role);
  const reports = useReports(clientId);
  const canGenerate = role === "admin" || role === "manager";
  const items = reports.data?.pages.flatMap((p) => p.items) ?? [];
  const [openId, setOpenId] = useState<string | null>(null);

  if (openId) return <ReportView reportId={openId} onBack={() => setOpenId(null)} />;

  return (
    <div className="flex flex-col gap-10">
      {canGenerate ? (
        <NewReport clientId={clientId} />
      ) : (
        <p className="text-sm text-muted-foreground">
          Admins and managers make the reports. You can read them here.
        </p>
      )}
      <section aria-labelledby="reports-heading" className="flex flex-col gap-3">
        <h2 id="reports-heading" className="font-heading text-xl font-semibold">
          Reports
        </h2>
        {reports.isLoading ? (
          <Skeleton data-testid="reports-skeleton" className="h-24 w-full" />
        ) : reports.isError ? (
          <p className="text-sm text-muted-foreground">Couldn&apos;t load the reports.</p>
        ) : items.length === 0 ? (
          <p className="border-y py-6 text-sm text-muted-foreground">
            No reports yet. {canGenerate && "Pick a month and generate the first one."}
          </p>
        ) : (
          <>
            <ul>
              {items.map((r) => (
                <Row key={r.id} report={r} canDelete={canGenerate} clientId={clientId} onOpen={setOpenId} />
              ))}
            </ul>
            {reports.hasNextPage && (
              <Button
                variant="outline"
                className="w-fit"
                disabled={reports.isFetchingNextPage}
                onClick={() => reports.fetchNextPage()}
              >
                {reports.isFetchingNextPage ? "Loading…" : "Show older reports"}
              </Button>
            )}
          </>
        )}
      </section>
    </div>
  );
}
