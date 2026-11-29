import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { CompetitorsSection } from "@/components/competitors/competitors-section";
import { ApiError } from "@/lib/api/problem";
import { useSession, type Role } from "@/lib/auth/session-store";

const summary = {
  pages_crawled: 12,
  truncated: false,
  signals: {
    pages: 12,
    https: true,
    title_pct: 100,
    description_pct: 80,
    single_h1_pct: 90,
    structured_data_pct: 50,
    open_graph_pct: 60,
    images_missing_alt: 4,
  },
  sitemap: { present: true, urls: 340 },
  cadence: { dated_urls: 300, latest: "2026-11-20", last_30d: 7, last_90d: 20, per_month: 6.5 },
  keywords: [{ term: "solar", score: 9 }],
  topics: [{ term: "heat pumps", score: 5 }],
  pagespeed: {
    status: "done",
    results: [
      { url: "https://r.test/", strategy: "mobile", score: 61, lcp_ms: 1, cls: 0, tbt_ms: 1, error: null },
      { url: "https://r.test/", strategy: "desktop", score: 88, lcp_ms: 1, cls: 0, tbt_ms: 1, error: null },
    ],
  },
};
const analysis = (over = {}) => ({
  id: "a1",
  status: "succeeded",
  summary,
  error: null,
  created_at: "2026-11-29T10:00:00Z",
  finished_at: "2026-11-29T10:02:00Z",
  job_id: null,
  ...over,
});
const competitor = (over = {}) => ({
  id: "k1",
  client_id: "c1",
  name: "Rival",
  url: "https://r.test",
  created_at: "",
  latest: analysis(),
  ...over,
});

let list: { data?: unknown[]; isLoading: boolean; isError: boolean; progress: object } = {
  data: [competitor()],
  isLoading: false,
  isError: false,
  progress: {},
};
let gap: { data?: unknown; isLoading: boolean; error: unknown } = {
  data: {
    competitors: [],
    shared_keywords: [{ term: "pumps", competitors: 2 }],
    shared_topics: [{ term: "heat pumps", competitors: 2 }],
  },
  isLoading: false,
  error: null,
};
vi.mock("@/components/insights/insights-panel", () => ({
  InsightsPanel: ({ path }: { path: string }) => <div>insights {path}</div>,
}));
const add = vi.fn();
const remove = vi.fn();
const analyse = vi.fn();
vi.mock("@/lib/queries/competitors", async (orig) => ({
  ...(await orig<typeof import("@/lib/queries/competitors")>()),
  useCompetitors: () => list,
  useGap: () => gap,
  useAddCompetitor: () => ({ mutateAsync: (...a: unknown[]) => add(...a), isPending: false }),
  useDeleteCompetitor: () => ({ mutate: (...a: unknown[]) => remove(...a), isPending: false }),
  useAnalyseCompetitor: () => ({ mutateAsync: (...a: unknown[]) => analyse(...a), isPending: false }),
}));

function as(role: Role) {
  useSession.getState().setSession("t", {
    user_id: "u",
    tenant_id: "t",
    role,
    email: "a@b.co",
    tenant_name: "Acme Agency",
  });
}

beforeEach(() => {
  list = { data: [competitor()], isLoading: false, isError: false, progress: {} };
  gap = {
    data: {
      competitors: [],
      shared_keywords: [{ term: "pumps", competitors: 2 }],
      shared_topics: [{ term: "heat pumps", competitors: 2 }],
    },
    isLoading: false,
    error: null,
  };
  add.mockReset();
  remove.mockReset();
  analyse.mockReset();
  useSession.getState().clear();
});

describe("results", () => {
  it("shows the analysis of a competitor", () => {
    as("manager");
    render(<CompetitorsSection clientId="c1" />);
    expect(screen.getByText("Rival")).toBeInTheDocument();
    expect(screen.getByText("340")).toBeInTheDocument(); // sitemap URLs
    expect(screen.getByText("61")).toBeInTheDocument(); // mobile speed
    expect(screen.getByText("88")).toBeInTheDocument(); // desktop speed
    expect(screen.getByText("solar")).toBeInTheDocument();
    expect(screen.getByText(/Latest sitemap change 2026-11-20/)).toBeInTheDocument();
  });

  it("says when page speed was not measured", () => {
    as("manager");
    list.data = [
      competitor({
        latest: analysis({
          summary: { ...summary, pagespeed: { status: "skipped", reason: "x", results: [] } },
        }),
      }),
    ];
    render(<CompetitorsSection clientId="c1" />);
    expect(screen.getByText(/Page speed not measured/)).toBeInTheDocument();
  });

  it("shows progress while an analysis runs, and why one failed or was cancelled", () => {
    as("manager");
    list.data = [
      competitor({ latest: analysis({ status: "running", summary: null, job_id: "j1" }) }),
    ];
    list.progress = { k1: { progress: 40, message: "Crawled 10 pages" } };
    const { rerender } = render(<CompetitorsSection clientId="c1" />);
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "40");
    expect(screen.getByText("Crawled 10 pages")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Analysing…" })).toBeDisabled();

    list.data = [
      competitor({
        latest: analysis({ status: "failed", summary: null, error: "Could not read the competitor's website." }),
      }),
    ];
    rerender(<CompetitorsSection clientId="c1" />);
    expect(screen.getByText("Could not read the competitor's website.")).toBeInTheDocument();

    list.data = [competitor({ latest: analysis({ status: "cancelled", summary: null }) })];
    rerender(<CompetitorsSection clientId="c1" />);
    expect(screen.getByText("The analysis was cancelled.")).toBeInTheDocument();
  });

  it("shows the gap analysis, or why it is not ready", () => {
    as("manager");
    const { rerender } = render(<CompetitorsSection clientId="c1" />);
    expect(screen.getByText("pumps")).toBeInTheDocument();
    expect(screen.getByText("insights /clients/c1/competitors/insights")).toBeInTheDocument();
    gap = {
      data: undefined,
      isLoading: false,
      error: new ApiError(409, "Conflict", "Run a website audit for this client first."),
    };
    rerender(<CompetitorsSection clientId="c1" />);
    expect(screen.getByText("Run a website audit for this client first.")).toBeInTheDocument();
  });

  it("hides the gap until a competitor has been analysed", () => {
    as("manager");
    list.data = [competitor({ latest: null })];
    render(<CompetitorsSection clientId="c1" />);
    expect(screen.getByText("Not analysed yet")).toBeInTheDocument();
    expect(screen.queryByText("Gap analysis")).not.toBeInTheDocument();
  });

  it("says so when there are no competitors", () => {
    as("manager");
    list.data = [];
    render(<CompetitorsSection clientId="c1" />);
    expect(screen.getByText("No competitors yet")).toBeInTheDocument();
  });
});

describe("changing competitors", () => {
  it("lets a member read but not change anything", () => {
    as("member");
    render(<CompetitorsSection clientId="c1" />);
    expect(screen.getByText("Rival")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add competitor" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Analyse again" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove" })).not.toBeInTheDocument();
  });

  it("adds a competitor and clears the form", async () => {
    as("admin");
    add.mockResolvedValue({});
    render(<CompetitorsSection clientId="c1" />);
    await userEvent.type(screen.getByLabelText("Competitor name"), " Other ");
    await userEvent.type(screen.getByLabelText("Competitor website"), "https://other.test");
    await userEvent.click(screen.getByRole("button", { name: "Add competitor" }));
    expect(add).toHaveBeenCalledWith({ name: "Other", url: "https://other.test" });
    expect(await screen.findByLabelText("Competitor name")).toHaveValue("");
  });

  it("shows why a competitor could not be added", async () => {
    as("admin");
    add.mockRejectedValue(new ApiError(422, "Unprocessable Entity", "Website must start with http:// or https://"));
    render(<CompetitorsSection clientId="c1" />);
    await userEvent.type(screen.getByLabelText("Competitor name"), "X");
    await userEvent.type(screen.getByLabelText("Competitor website"), "ftp://x");
    await userEvent.click(screen.getByRole("button", { name: "Add competitor" }));
    expect(await screen.findByText(/must start with http/)).toBeInTheDocument();
  });

  it("stops adding at the limit of five", () => {
    as("admin");
    list.data = Array.from({ length: 5 }, (_, i) => competitor({ id: `k${i}`, name: `R${i}` }));
    render(<CompetitorsSection clientId="c1" />);
    expect(screen.getByRole("button", { name: "Add competitor" })).toBeDisabled();
    expect(screen.getByText(/5 of 5 competitors added/)).toBeInTheDocument();
  });

  it("starts an analysis and removes a competitor", async () => {
    as("manager");
    analyse.mockResolvedValue({});
    render(<CompetitorsSection clientId="c1" />);
    await userEvent.click(screen.getByRole("button", { name: "Analyse again" }));
    expect(analyse).toHaveBeenCalledWith("k1");
    await userEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(remove).toHaveBeenCalledWith("k1");
  });

  it("shows why an analysis could not start", async () => {
    as("manager");
    analyse.mockRejectedValue(new ApiError(409, "Conflict", "An analysis is already running for this competitor."));
    render(<CompetitorsSection clientId="c1" />);
    await userEvent.click(screen.getByRole("button", { name: "Analyse again" }));
    expect(await screen.findByText(/already running/)).toBeInTheDocument();
  });
});
