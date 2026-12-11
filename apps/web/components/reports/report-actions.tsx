"use client";

import { useState } from "react";
import { toast } from "sonner";
import { FormError } from "@/components/auth/auth-card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { downloadReportPdf } from "@/lib/api/report-pdf";
import { ApiError } from "@/lib/api/problem";
import { useRevokeShare, useShareReport, type ReportDetail } from "@/lib/queries/reports";

const LABEL = "font-mono text-[11px] uppercase tracking-[0.14em] text-muted-foreground";
const EXPIRIES = [
  { days: 7, label: "7 days" },
  { days: 14, label: "14 days" },
  { days: 30, label: "30 days" },
  { days: 90, label: "90 days" },
] as const;

const problem = (err: unknown) =>
  err instanceof ApiError ? err.detail : "Something went wrong. Please try again.";

function SharePanel({ report }: { report: ReportDetail }) {
  const share = useShareReport(report.id);
  const revoke = useRevokeShare(report.id);
  const [days, setDays] = useState<number>(14);
  const [now] = useState(() => Date.now()); // when the panel opened; render stays pure
  // The address exists only in the answer to creating it, so it lives only here, until closed.
  const [link, setLink] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const expires = report.share_expires_at ? new Date(report.share_expires_at) : null;
  const live = expires !== null && expires.getTime() > now;

  async function create() {
    setError(null);
    try {
      const made = await share.mutateAsync(days);
      setLink(made.url);
    } catch (err) {
      setError(problem(err));
    }
  }

  async function stop() {
    setError(null);
    try {
      await revoke.mutateAsync();
      setLink(null);
      setConfirming(false);
      toast.success("The link no longer works");
    } catch (err) {
      setError(problem(err));
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(link ?? "");
      toast.success("Link copied");
    } catch {
      toast.error("Couldn't copy. Select the link and copy it by hand.");
    }
  }

  return (
    <section aria-labelledby="report-share" className="flex max-w-2xl flex-col gap-4 border-y py-4">
      <h2 id="report-share" className="font-heading text-xl font-semibold">
        Share with the client
      </h2>
      <p role="status" className="text-sm text-muted-foreground">
        {live
          ? `Anyone with the link can read this report until ${expires.toISOString().slice(0, 10)}.`
          : expires
            ? "The link has expired."
            : "Nobody has a link to this report."}
      </p>
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex flex-col gap-2">
          <Label htmlFor="share-days" className={LABEL}>
            Link works for
          </Label>
          <select
            id="share-days"
            className="h-11 rounded-md border bg-transparent px-3 text-sm"
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
          >
            {EXPIRIES.map((e) => (
              <option key={e.days} value={e.days} className="bg-background">
                {e.label}
              </option>
            ))}
          </select>
        </div>
        <Button className="h-11 px-4" disabled={share.isPending} onClick={create}>
          {share.isPending ? "Making the link…" : live ? "Replace the link" : "Create a link"}
        </Button>
        {live &&
          (confirming ? (
            <>
              <Button variant="destructive" className="h-11 px-4" disabled={revoke.isPending} onClick={stop}>
                Confirm stop sharing
              </Button>
              <Button variant="outline" className="h-11 px-4" onClick={() => setConfirming(false)}>
                Keep sharing
              </Button>
            </>
          ) : (
            <Button variant="outline" className="h-11 px-4" onClick={() => setConfirming(true)}>
              Stop sharing
            </Button>
          ))}
      </div>
      {link && (
        <div className="flex flex-col gap-2">
          <Label htmlFor="share-link" className={LABEL}>
            Link
          </Label>
          <div className="flex gap-2">
            <Input id="share-link" readOnly className="h-11" value={link} onFocus={(e) => e.target.select()} />
            <Button variant="outline" className="h-11 px-4" onClick={copy}>
              Copy link
            </Button>
          </div>
          <p className="text-sm text-muted-foreground">
            This link is shown once. Copy it now: it can&apos;t be shown again, and making another link
            stops this one working.
          </p>
        </div>
      )}
      {error && <FormError message={error} />}
    </section>
  );
}

/** What can be done with a finished report: download the PDF and, for admins and managers, share it. */
export function ReportActions({ report, canShare }: { report: ReportDetail; canShare: boolean }) {
  const [downloading, setDownloading] = useState(false);

  async function download() {
    setDownloading(true);
    try {
      await downloadReportPdf(report.id);
    } catch (err) {
      toast.error(problem(err));
    } finally {
      setDownloading(false);
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center gap-3">
        {report.pdf_size ? (
          <Button variant="outline" className="h-11 px-4" disabled={downloading} onClick={download}>
            {downloading ? "Downloading…" : "Download PDF"}
          </Button>
        ) : (
          <p className="text-sm text-muted-foreground">No PDF was made for this report.</p>
        )}
      </div>
      {canShare && <SharePanel report={report} />}
    </div>
  );
}
