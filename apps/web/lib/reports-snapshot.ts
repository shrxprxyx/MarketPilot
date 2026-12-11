// The report snapshot the API stores (apps/api/app/reports/snapshot.py) and how its numbers
// are put into words. Every metric is a block of current, previous, delta and delta_pct.

export type Delta = {
  current: number | null;
  previous: number | null;
  delta: number | null;
  delta_pct: number | null;
};

export type Snapshot = {
  client: { name: string; website: string | null };
  period: { start: string; end: string; previous_start: string; previous_end: string };
  generated_at: string;
  sections: string[];
  warnings: string[];
  summary?: { sentences: string[] };
  audit?: {
    trend: { month: string; score: number }[];
    latest: number;
    previous: number | null;
    delta: Delta;
  };
  traffic?: {
    deltas: Record<string, Delta>;
    channels: { channel: string; sessions: number }[];
    top_pages: { path: string; views: number }[];
    partial: boolean;
  };
  search?: {
    deltas: Record<string, Delta>;
    top_queries: { query: string; clicks: number; impressions: number }[];
    partial: boolean;
  };
  social?: { by_platform: { platform: string; handle: string; metrics: Record<string, Delta> }[] };
  content?: {
    counts: Record<string, Delta>;
    by_type: Record<string, number>;
    top_pieces: { title: string; type: string; status: string; seo_score: number | null; voice_score: number | null }[];
  };
  tasks?: {
    completed: Delta;
    on_time_rate: Delta;
    median_cycle_hours: Delta;
    by_priority: Record<string, number>;
  };
  next_month?: {
    month: string;
    strategy_status: string;
    summary: string;
    objectives: string[];
    upcoming_calendar_items: { date: string; channel: string; topic: string }[];
  };
};

/** The AI insights of a report. Staff see every one with its flags; a share link carries only the
 * insights whose figures were found in the snapshot, with no flags and no `summary_warnings`. */
export type Insight = { text: string; metric: string; warnings?: string[] };
export type ReportInsights = {
  summary: string | null;
  summary_warnings?: string[];
  wins: Insight[];
  concerns: Insight[];
  next_steps: Insight[];
};

/** What a share link returns (apps/api/app/api/v1/public_reports.py). */
export type PublicReport = {
  period_start: string;
  period_end: string;
  data: Partial<Snapshot>;
  insights: ReportInsights | null;
  branding: {
    name: string;
    logo_url: string | null;
    primary_color: string | null;
    report_footer: string | null;
  };
};

/** How a metric's numbers are written. "rate" values are already percents (7.5 means 7.5%). */
export type Kind = "count" | "rate" | "share" | "hours" | "score";

const plain = (n: number) => n.toLocaleString("en-US", { maximumFractionDigits: 2 });

export function formatValue(value: number | null, kind: Kind): string {
  if (value === null) return "No data";
  if (kind === "rate") return `${plain(value)}%`;
  if (kind === "share") return `${plain(Math.round(value * 1000) / 10)}%`;
  if (kind === "hours") return `${plain(value)} h`;
  return plain(value);
}

export type Change = {
  /** "+12.4% (was 1,820)", or "No data" when a month is missing. Always carries the sign. */
  text: string;
  direction: "up" | "down" | "flat" | "none";
  /** Whether the move is good news; null when it is neither (no change, or no data). */
  good: boolean | null;
};

/**
 * The change as plain text, so colour and icon are never the only signal. A rate or share moves
 * in points, a count in percent; a previous of 0 has no percent, so the plain difference shows.
 * `lowerIsBetter` is for metrics such as search position.
 */
export function describeChange(d: Delta, kind: Kind, lowerIsBetter = false): Change {
  if (d.current === null || d.previous === null || d.delta === null) {
    return { text: "No data", direction: "none", good: null };
  }
  const was = `(was ${formatValue(d.previous, kind)})`;
  if (d.delta === 0) return { text: `No change ${was}`, direction: "flat", good: null };
  const up = d.delta > 0;
  const sign = up ? "+" : "−";
  const size = Math.abs(d.delta);
  let moved: string;
  if (kind === "share") moved = `${sign}${plain(Math.round(size * 1000) / 10)} pts`;
  else if (kind === "rate") moved = `${sign}${plain(size)} pts`;
  else if (d.delta_pct !== null) moved = `${sign}${plain(Math.abs(d.delta_pct))}%`;
  else moved = `${sign}${formatValue(size, kind)}`;
  return { text: `${moved} ${was}`, direction: up ? "up" : "down", good: up !== lowerIsBetter };
}
