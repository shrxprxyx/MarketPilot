import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ReportActions } from "@/components/reports/report-actions";
import { ApiError } from "@/lib/api/problem";
import type { ReportDetail } from "@/lib/queries/reports";

const share = vi.fn();
const revoke = vi.fn();
const download = vi.fn();
vi.mock("@/lib/queries/reports", () => ({
  useShareReport: () => ({ mutateAsync: share, isPending: false }),
  useRevokeShare: () => ({ mutateAsync: revoke, isPending: false }),
}));
vi.mock("@/lib/api/report-pdf", () => ({ downloadReportPdf: (id: string) => download(id) }));

const DAY = 24 * 60 * 60 * 1000;
const report = (over: Partial<ReportDetail> = {}): ReportDetail => ({
  id: "r1", client_id: "c1", period_start: "2026-03-01", period_end: "2026-03-31", status: "ready",
  sections: [], job_id: null, created_by: null, created_at: "2026-04-02T10:00:00Z", data: {},
  insights: null, pdf_size: 1234, share_expires_at: null, ...over,
});

beforeEach(() => {
  share.mockReset();
  revoke.mockReset();
  download.mockReset();
});

describe("ReportActions", () => {
  it("downloads the PDF for any role, and says so when the report has none", async () => {
    const user = userEvent.setup();
    const { rerender } = render(<ReportActions report={report()} canShare={false} />);
    await user.click(screen.getByRole("button", { name: "Download PDF" }));
    expect(download).toHaveBeenCalledWith("r1");
    rerender(<ReportActions report={report({ pdf_size: null })} canShare={false} />);
    expect(screen.queryByRole("button", { name: "Download PDF" })).not.toBeInTheDocument();
    expect(screen.getByText("No PDF was made for this report.")).toBeInTheDocument();
  });

  it("offers sharing only to those who may share", () => {
    const { rerender } = render(<ReportActions report={report()} canShare={false} />);
    expect(screen.queryByRole("heading", { name: "Share with the client" })).not.toBeInTheDocument();
    rerender(<ReportActions report={report()} canShare />);
    expect(screen.getByRole("heading", { name: "Share with the client" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Nobody has a link");
  });

  it("makes a link with the chosen expiry, shows it once, and copies it", async () => {
    const user = userEvent.setup();
    share.mockResolvedValue({ url: "https://app.example/r/abc123", expires_at: "2026-12-24T00:00:00Z" });
    render(<ReportActions report={report()} canShare />);
    await user.selectOptions(screen.getByLabelText("Link works for"), "30");
    await user.click(screen.getByRole("button", { name: "Create a link" }));
    expect(share).toHaveBeenCalledWith(30);
    expect(await screen.findByLabelText("Link")).toHaveValue("https://app.example/r/abc123");
    expect(screen.getByText(/shown once/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Copy link" }));
    expect(await navigator.clipboard.readText()).toBe("https://app.example/r/abc123");
  });

  it("says when the link works until, offers to replace it, and revokes after a confirmation", async () => {
    const user = userEvent.setup();
    revoke.mockResolvedValue(undefined);
    const until = new Date(Date.now() + 5 * DAY).toISOString();
    render(<ReportActions report={report({ share_expires_at: until })} canShare />);
    expect(screen.getByRole("status")).toHaveTextContent(`until ${until.slice(0, 10)}`);
    expect(screen.getByRole("button", { name: "Replace the link" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Stop sharing" }));
    expect(revoke).not.toHaveBeenCalled(); // one click is not enough
    await user.click(screen.getByRole("button", { name: "Confirm stop sharing" }));
    expect(revoke).toHaveBeenCalledTimes(1);
  });

  it("can back out of stopping", async () => {
    const user = userEvent.setup();
    const until = new Date(Date.now() + 5 * DAY).toISOString();
    render(<ReportActions report={report({ share_expires_at: until })} canShare />);
    await user.click(screen.getByRole("button", { name: "Stop sharing" }));
    await user.click(screen.getByRole("button", { name: "Keep sharing" }));
    expect(screen.getByRole("button", { name: "Stop sharing" })).toBeInTheDocument();
    expect(revoke).not.toHaveBeenCalled();
  });

  it("says an old link has expired, and offers a new one rather than a stop button", () => {
    const past = new Date(Date.now() - DAY).toISOString();
    render(<ReportActions report={report({ share_expires_at: past })} canShare />);
    expect(screen.getByRole("status")).toHaveTextContent("The link has expired.");
    expect(screen.getByRole("button", { name: "Create a link" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Stop sharing" })).not.toBeInTheDocument();
  });

  it("shows what the API said when it refuses", async () => {
    const user = userEvent.setup();
    share.mockRejectedValue(new ApiError(409, "Conflict", "Only a finished report can be shared."));
    render(<ReportActions report={report()} canShare />);
    await user.click(screen.getByRole("button", { name: "Create a link" }));
    expect(await screen.findByText("Only a finished report can be shared.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Link")).not.toBeInTheDocument();
  });
});
