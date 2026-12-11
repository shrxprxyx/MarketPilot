import { SnapshotView } from "@/components/reports/report-view";
import type { PublicReport } from "@/lib/reports-snapshot";

const HEX = /^#[0-9a-fA-F]{6}$/;

/** A report as the client sees it through a share link: the tenant's name, logo, colour and footer,
 * and nothing that names this product. No app shell, no navigation, and it prints cleanly. */
export function PublicReportView({ report, token }: { report: PublicReport; token: string }) {
  const { branding, data, insights } = report;
  const accent = branding.primary_color && HEX.test(branding.primary_color) ? branding.primary_color : null;
  return (
    <div
      className="report-light min-h-svh flex-1"
      style={accent ? ({ "--primary": accent } as React.CSSProperties) : undefined}
    >
      <main className="mx-auto flex max-w-3xl flex-col gap-10 px-4 pt-10 pb-8 sm:px-6">
        <header className="flex flex-col gap-4">
          {branding.logo_url ? (
            // eslint-disable-next-line @next/next/no-img-element -- the tenant's own logo, any host
            <img
              src={branding.logo_url}
              alt={branding.name}
              referrerPolicy="no-referrer"
              className="max-h-16 w-auto max-w-56 self-start object-contain"
            />
          ) : (
            <p className="font-heading text-lg font-semibold">{branding.name}</p>
          )}
          <div>
            <p className="font-mono text-[11px] uppercase tracking-[0.18em] text-muted-foreground">
              Monthly report
            </p>
            <h1 className="font-heading text-3xl font-semibold tracking-tight" style={accent ? { color: accent } : undefined}>
              {data.client?.name} · {report.period_start.slice(0, 7)}
            </h1>
            <p className="mt-1 text-xs text-muted-foreground">
              Compared with {data.period?.previous_start.slice(0, 7)}.
            </p>
          </div>
          <a
            href={`/api/public/reports/${encodeURIComponent(token)}/pdf`}
            download
            className="inline-flex h-11 w-fit items-center rounded-md border px-4 text-sm font-medium print:hidden"
          >
            Download PDF
          </a>
        </header>
        <SnapshotView data={data} insights={insights} />
      </main>
      {branding.report_footer && (
        <footer className="mx-auto max-w-3xl border-t px-4 py-4 text-xs text-muted-foreground sm:px-6">
          {branding.report_footer}
        </footer>
      )}
    </div>
  );
}
