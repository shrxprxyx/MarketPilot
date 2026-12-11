import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ReportView, SnapshotView } from "@/components/reports/report-view";
import type { ReportDetail } from "@/lib/queries/reports";
import type { Snapshot } from "@/lib/reports-snapshot";

const delta = (current: number | null, previous: number | null, pct: number | null) => ({
  current, previous, delta: current !== null && previous !== null ? current - previous : null, delta_pct: pct,
});

const data: Partial<Snapshot> = {
  client: { name: "Acme", website: null },
  period: { start: "2026-03-01", end: "2026-03-31", previous_start: "2026-02-01", previous_end: "2026-02-28" },
  generated_at: "2026-04-02T10:00:00Z",
  warnings: ["Google is not linked to this client: the search section is omitted."],
  summary: { sentences: ["Sessions up 12.3% to 1,820 (was 1,620)."] },
  audit: {
    trend: [{ month: "2026-02", score: 80 }, { month: "2026-03", score: 90 }],
    latest: 90, previous: 80, delta: delta(90, 80, 12.5),
  },
  traffic: {
    deltas: { sessions: delta(1820, 1620, 12.3), users: delta(900, 800, 12.5), conversions: delta(40, 0, null) },
    channels: [{ channel: "Organic", sessions: 900 }], top_pages: [], partial: true,
  },
  tasks: {
    completed: delta(2, 4, -50),
    on_time_rate: delta(0.5, null, null),
    median_cycle_hours: delta(24, 30, -20),
    by_priority: { p1: 1, p2: 1, p3: 0, p4: 0 },
  },
  next_month: {
    month: "2026-04", strategy_status: "draft", summary: "Grow reach", objectives: ["More leads"],
    upcoming_calendar_items: [{ date: "2026-04-02", channel: "blog", topic: "Topic 2" }],
  },
};

let result: { data?: ReportDetail; isLoading: boolean; isError: boolean };
vi.mock("@/lib/queries/reports", () => ({
  useReport: () => result,
  useShareReport: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useRevokeShare: () => ({ mutateAsync: vi.fn(), isPending: false }),
}));

const detail = (over: Partial<ReportDetail> = {}): ReportDetail => ({
  id: "r1", client_id: "c1", period_start: "2026-03-01", period_end: "2026-03-31", status: "ready",
  sections: [], job_id: null, created_by: null, created_at: "2026-04-02T10:00:00Z", data, insights: null, pdf_size: null,
  share_expires_at: null, ...over,
});

// A label also appears inside a chart; the row is the list item that holds it.
const row = (label: string) =>
  screen.getAllByText(label).map((e) => e.closest("li")).find(Boolean)!;

describe("SnapshotView", () => {
  it("shows every change as text with its sign and the old value, plus an icon", () => {
    render(<SnapshotView data={data} />);
    const sessions = row("Sessions");
    expect(sessions).toHaveTextContent("1,820");
    expect(sessions).toHaveTextContent("+12.3% (was 1,620)");
    expect(within(sessions).getByText("+12.3% (was 1,620)").previousElementSibling).toHaveAttribute("aria-hidden", "true");
    expect(row("Key events")).toHaveTextContent("+40 (was 0)");
    expect(row("Completed")).toHaveTextContent("−50% (was 4)");
    expect(row("On time")).toHaveTextContent("No data");
    expect(row("Median cycle time")).toHaveTextContent("24 h");
  });

  it("gives each chart a label that says what it shows, next to the same numbers as text", () => {
    render(<SnapshotView data={data} />);
    expect(screen.getByRole("img", { name: "Audit score by month, latest 90" })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /Traffic this month against last month/ })).toBeInTheDocument();
    expect(screen.getByText("2026-02").closest("li")).toHaveTextContent("80");
  });

  it("lists what was left out, flags a partial month and a draft strategy", () => {
    render(<SnapshotView data={data} />);
    expect(screen.getByRole("complementary", { name: "Left out of this report" })).toHaveTextContent(
      "the search section is omitted",
    );
    expect(screen.getByText(/Traffic for this month is partial/)).toBeInTheDocument();
    expect(screen.getByText("Draft strategy")).toBeInTheDocument();
    expect(screen.getByText("Next month plan · 2026-04")).toBeInTheDocument();
  });

  it("shows only the sections the snapshot has", () => {
    render(<SnapshotView data={{ summary: { sentences: [] }, warnings: [] }} />);
    expect(screen.getByText("Nothing to compare with last month.")).toBeInTheDocument();
    expect(screen.queryByText("Traffic")).not.toBeInTheDocument();
    expect(screen.queryByRole("complementary")).not.toBeInTheDocument();
  });
});

describe("ReportView", () => {
  it("shows the header and goes back", async () => {
    result = { data: detail(), isLoading: false, isError: false };
    const onBack = vi.fn();
    render(<ReportView reportId="r1" onBack={onBack} />);
    expect(screen.getByText("Acme · 2026-03")).toBeInTheDocument();
    expect(screen.getByText(/Compared with 2026-02/)).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Back to reports" }));
    expect(onBack).toHaveBeenCalled();
  });

  it("explains a report that is building, failed, loading or missing", () => {
    result = { data: detail({ status: "building", data: {} }), isLoading: false, isError: false };
    const { rerender } = render(<ReportView reportId="r1" onBack={vi.fn()} />);
    expect(screen.getByRole("status")).toHaveTextContent("still being built");
    result = { data: detail({ status: "failed", data: {} }), isLoading: false, isError: false };
    rerender(<ReportView reportId="r1" onBack={vi.fn()} />);
    expect(screen.getByText(/could not be built/)).toBeInTheDocument();
    result = { isLoading: true, isError: false };
    rerender(<ReportView reportId="r1" onBack={vi.fn()} />);
    expect(screen.getByTestId("report-skeleton")).toBeInTheDocument();
    result = { isLoading: false, isError: true };
    rerender(<ReportView reportId="r1" onBack={vi.fn()} />);
    expect(screen.getByText(/Couldn't load this report/)).toBeInTheDocument();
  });
});
