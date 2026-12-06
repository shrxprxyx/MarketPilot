import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AnalyticsPage } from "@/components/analytics/analytics-page";
import { useSession } from "@/lib/auth/session-store";
import type { TeamAnalytics } from "@/lib/queries/analytics";

const load = { cards: 0, hours: 0, todo: 0, doing: 0, review: 0 };
let result: { data?: TeamAnalytics; isLoading: boolean; isError: boolean };
const asked: { period: unknown; client?: string }[] = [];
vi.mock("@/lib/queries/analytics", () => ({
  useTeamAnalytics: (period: unknown, client?: string) => {
    asked.push({ period, client });
    return result;
  },
}));
vi.mock("@/components/analytics/progress-card", () => ({
  ProgressCard: (p: { clientId: string; month: string }) => (
    <div data-testid="progress" data-client={p.clientId} data-month={p.month} />
  ),
}));
vi.mock("@/lib/queries/clients", () => ({
  useClients: () => ({ data: { items: [{ id: "c1", name: "Acme" }] } }),
}));

const data: TeamAnalytics = {
  timezone: "UTC",
  members: [
    {
      user_id: "u1", email: "sam@x.test", completed: 4, on_time_rate: 0.5,
      median_cycle_hours: 24, p90_cycle_hours: 40.5,
      workload: { ...load, cards: 3, hours: 6.5, doing: 3 },
    },
    {
      user_id: null, email: null, completed: 1, on_time_rate: null,
      median_cycle_hours: null, p90_cycle_hours: null, workload: load,
    },
  ],
  clients: [
    { client_id: "c1", name: "Acme", completed: 5, open: 3, workload: { ...load, cards: 3, hours: 6.5 } },
  ],
};

function signIn(role: "admin" | "member") {
  useSession.setState({ me: { role } as never });
}

beforeEach(() => {
  asked.length = 0;
  result = { data, isLoading: false, isError: false };
  signIn("admin");
});

describe("AnalyticsPage", () => {
  it("shows each person's numbers, with No data instead of 0 where nothing could be measured", () => {
    render(<AnalyticsPage />);
    const sam = screen.getByRole("row", { name: /sam@x.test/ });
    expect(sam).toHaveTextContent("4");
    expect(sam).toHaveTextContent("50%");
    expect(sam).toHaveTextContent("24 h");
    expect(sam).toHaveTextContent("40.5 h");
    const nobody = screen.getByRole("row", { name: /Unassigned/ });
    expect(nobody).toHaveTextContent("No data");
  });

  it("prints the workload as text beside each bar and the per-client table", () => {
    render(<AnalyticsPage />);
    expect(screen.getByText("3 cards · 6.5 h")).toBeInTheDocument();
    expect(screen.getByRole("row", { name: /Acme/ })).toHaveTextContent("5");
  });

  it("asks again for another period and for one client", async () => {
    render(<AnalyticsPage />);
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("Period"), "last-month");
    await user.selectOptions(screen.getByLabelText("Client"), "c1");
    expect(asked.at(-1)?.client).toBe("c1");
  });

  it("shows the progress card only once a client is picked", async () => {
    render(<AnalyticsPage />);
    expect(screen.queryByTestId("progress")).not.toBeInTheDocument();
    await userEvent.setup().selectOptions(screen.getByLabelText("Client"), "c1");
    expect(screen.getByTestId("progress")).toHaveAttribute("data-client", "c1");
  });

  it("explains a custom period that is too long instead of asking for it", async () => {
    render(<AnalyticsPage />);
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("Period"), "custom");
    const from = screen.getByLabelText("From");
    await user.clear(from);
    await user.type(from, "2020-01-01");
    expect(screen.getByRole("alert")).toHaveTextContent(/at most 366/);
    expect(screen.queryByText("Team")).not.toBeInTheDocument();
  });

  it("shows a member only their own numbers and no client table", () => {
    signIn("member");
    render(<AnalyticsPage />);
    expect(screen.getByRole("heading", { name: "Your numbers" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Clients" })).not.toBeInTheDocument();
  });

  it("shows a skeleton while loading, an error on failure and a note when empty", () => {
    result = { isLoading: true, isError: false };
    const { rerender } = render(<AnalyticsPage />);
    expect(screen.getByTestId("analytics-skeleton")).toBeInTheDocument();
    result = { isLoading: false, isError: true };
    rerender(<AnalyticsPage />);
    expect(screen.getByText(/Couldn't load/)).toBeInTheDocument();
    result = { data: { ...data, members: [], clients: [] }, isLoading: false, isError: false };
    rerender(<AnalyticsPage />);
    expect(screen.getByText(/Nothing completed or open/)).toBeInTheDocument();
  });
});
