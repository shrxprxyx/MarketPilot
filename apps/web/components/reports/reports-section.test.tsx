import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ReportsSection } from "@/components/reports/reports-section";
import { ApiError } from "@/lib/api/problem";
import { useSession } from "@/lib/auth/session-store";
import type { ReportSummary } from "@/lib/queries/reports";

const mutateAsync = vi.fn();
const cancel = vi.fn();
const remove = vi.fn();
vi.mock("@/components/reports/report-view", () => ({
  ReportView: ({ reportId, onBack }: { reportId: string; onBack: () => void }) => (
    <button onClick={onBack}>viewing {reportId}</button>
  ),
}));
let generating = { isPending: false, progress: null as null | { progress: number; message: string } };
let list: { data?: { pages: { items: ReportSummary[] }[] }; isLoading: boolean; isError: boolean; hasNextPage?: boolean };

vi.mock("@/lib/queries/reports", async (orig) => ({
  ...(await orig<typeof import("@/lib/queries/reports")>()),
  useReports: () => ({ ...list, fetchNextPage: vi.fn(), isFetchingNextPage: false }),
  useGenerateReport: () => ({ ...generating, mutateAsync, cancel }),
  useDeleteReport: () => ({ mutate: remove, isPending: false }),
}));

const report = (over: Partial<ReportSummary>): ReportSummary => ({
  id: "r1", client_id: "c1", period_start: "2026-03-01", period_end: "2026-03-31",
  status: "ready", sections: ["audit", "tasks"], job_id: null, created_by: null,
  created_at: "2026-04-02T10:00:00Z", ...over,
});

beforeEach(() => {
  vi.clearAllMocks();
  generating = { isPending: false, progress: null };
  list = { data: { pages: [{ items: [report({})] }] }, isLoading: false, isError: false };
  useSession.setState({ me: { role: "manager" } as never });
});

describe("ReportsSection", () => {
  it("lists reports with their month, sections and status", () => {
    list.data = {
      pages: [{ items: [report({}), report({ id: "r2", status: "failed", period_start: "2026-02-01" })] }],
    };
    render(<ReportsSection clientId="c1" />);
    expect(screen.getByText("2026-03")).toBeInTheDocument();
    expect(screen.getAllByText(/Audit score trend, Tasks completed/)).toHaveLength(2);
    expect(screen.getByText("Ready")).toBeInTheDocument();
    expect(screen.getByText("Failed")).toBeInTheDocument();
  });

  it("starts a report for the chosen month and only the ticked sections", async () => {
    mutateAsync.mockResolvedValue("r9");
    render(<ReportsSection clientId="c1" />);
    const user = userEvent.setup();
    for (const name of ["Traffic", "Search performance", "Social", "Content", "Next month plan"]) {
      await user.click(screen.getByLabelText(name));
    }
    await user.click(screen.getByRole("button", { name: "Generate report" }));
    const request = mutateAsync.mock.calls[0][0];
    expect(request.month).toMatch(/^\d{4}-\d{2}$/);
    expect(request.sections).toEqual(["summary", "audit", "tasks"]);
  });

  it("refuses an empty selection and a future month without calling the API", async () => {
    render(<ReportsSection clientId="c1" />);
    const user = userEvent.setup();
    await user.click(screen.getByLabelText("Executive summary"));
    for (const s of ["Audit score trend", "Traffic", "Search performance", "Social", "Content", "Tasks completed", "Next month plan"]) {
      await user.click(screen.getByLabelText(s));
    }
    await user.click(screen.getByRole("button", { name: "Generate report" }));
    expect(screen.getByText("Pick at least one section.")).toBeInTheDocument();
    await user.click(screen.getByLabelText("Tasks completed"));
    await user.clear(screen.getByLabelText("Month"));
    await user.type(screen.getByLabelText("Month"), "2999-01");
    await user.click(screen.getByRole("button", { name: "Generate report" }));
    expect(screen.getByText("That month has not begun yet.")).toBeInTheDocument();
    expect(mutateAsync).not.toHaveBeenCalled();
  });

  it("shows the API's reason when the build fails", async () => {
    mutateAsync.mockRejectedValue(new ApiError(502, "Report failed", "Google went away."));
    render(<ReportsSection clientId="c1" />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Generate report" }));
    expect(await screen.findByText("Google went away.")).toBeInTheDocument();
  });

  it("shows progress and a Cancel button while a report builds", async () => {
    generating = { isPending: true, progress: { progress: 40, message: "Building audit" } };
    render(<ReportsSection clientId="c1" />);
    expect(screen.getByRole("status")).toHaveTextContent("Building audit (40%)");
    await userEvent.setup().click(screen.getByRole("button", { name: "Cancel" }));
    expect(cancel).toHaveBeenCalled();
  });

  it("opens a ready report, and offers Open for no other", async () => {
    list.data = { pages: [{ items: [report({}), report({ id: "r2", status: "failed" })] }] };
    render(<ReportsSection clientId="c1" />);
    expect(screen.getAllByRole("button", { name: /^Open the/ })).toHaveLength(1);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Open the 2026-03 report" }));
    await user.click(screen.getByRole("button", { name: "viewing r1" }));
    expect(screen.getByRole("button", { name: "Generate report" })).toBeInTheDocument();
  });

  it("asks twice before deleting", async () => {
    render(<ReportsSection clientId="c1" />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Delete the 2026-03 report" }));
    expect(remove).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Confirm delete" }));
    expect(remove.mock.calls[0][0]).toBe("r1");
  });

  it("lets a member read but not generate or delete", () => {
    useSession.setState({ me: { role: "member" } as never });
    render(<ReportsSection clientId="c1" />);
    expect(screen.queryByRole("button", { name: "Generate report" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Delete/ })).not.toBeInTheDocument();
    expect(screen.getByText("2026-03")).toBeInTheDocument();
  });

  it("explains loading, an error and an empty list", () => {
    list = { isLoading: true, isError: false };
    const { rerender } = render(<ReportsSection clientId="c1" />);
    expect(screen.getByTestId("reports-skeleton")).toBeInTheDocument();
    list = { isLoading: false, isError: true };
    rerender(<ReportsSection clientId="c1" />);
    expect(screen.getByText(/Couldn't load the reports/)).toBeInTheDocument();
    list = { data: { pages: [{ items: [] }] }, isLoading: false, isError: false };
    rerender(<ReportsSection clientId="c1" />);
    expect(screen.getByText(/No reports yet/)).toBeInTheDocument();
  });
});
