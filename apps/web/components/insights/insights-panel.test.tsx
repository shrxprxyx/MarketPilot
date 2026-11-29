import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { InsightsPanel } from "@/components/insights/insights-panel";
import { ApiError } from "@/lib/api/problem";
import { useSession, type Role } from "@/lib/auth/session-store";

const insight = {
  id: "i1",
  kind: "social",
  subject_id: "s1",
  content: {
    summary: "Video outperforms photos.",
    insights: [
      { title: "Post more video", detail: "Video gets more engagement.", action: "Publish two a week." },
    ],
  },
  model: "fake-model",
  created_at: "2026-11-29T10:00:00Z",
};

let state: { data?: unknown; isLoading: boolean } = { data: insight, isLoading: false };
const generate = vi.fn();
let pending = false;
vi.mock("@/lib/queries/insights", () => ({
  useInsight: () => state,
  useGenerateInsight: () => ({
    mutateAsync: (...a: unknown[]) => generate(...a),
    isPending: pending,
  }),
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
  state = { data: insight, isLoading: false };
  pending = false;
  generate.mockReset();
  useSession.getState().clear();
});

describe("InsightsPanel", () => {
  it("shows the summary, each insight with its next step, and who wrote it", () => {
    as("manager");
    render(<InsightsPanel path="/x" />);
    expect(screen.getByText("Video outperforms photos.")).toBeInTheDocument();
    expect(screen.getByText("Post more video")).toBeInTheDocument();
    expect(screen.getByText("Publish two a week.")).toBeInTheDocument();
    expect(screen.getByText(/Written by fake-model/)).toBeInTheDocument();
  });

  it("says so when there are no insights yet, and offers to generate them", () => {
    as("manager");
    state = { data: null, isLoading: false };
    render(<InsightsPanel path="/x" />);
    expect(screen.getByText("No insights yet")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Generate insights" })).toBeInTheDocument();
  });

  it("generates new insights on request", async () => {
    as("admin");
    generate.mockResolvedValue(insight);
    render(<InsightsPanel path="/x" />);
    await userEvent.click(screen.getByRole("button", { name: "Refresh insights" }));
    expect(generate).toHaveBeenCalledTimes(1);
  });

  it("shows why generating failed, such as the budget being used up", async () => {
    as("admin");
    generate.mockRejectedValue(new ApiError(402, "Payment Required", "Monthly AI budget reached."));
    render(<InsightsPanel path="/x" />);
    await userEvent.click(screen.getByRole("button", { name: "Refresh insights" }));
    expect(await screen.findByText("Monthly AI budget reached.")).toBeInTheDocument();
    generate.mockRejectedValue(new Error("boom"));
    await userEvent.click(screen.getByRole("button", { name: "Refresh insights" }));
    expect(await screen.findByText(/Something went wrong/)).toBeInTheDocument();
  });

  it("disables the button while writing", () => {
    as("admin");
    pending = true;
    render(<InsightsPanel path="/x" />);
    expect(screen.getByRole("button", { name: "Writing…" })).toBeDisabled();
  });

  it("lets a member read the insights but not generate them", () => {
    as("member");
    render(<InsightsPanel path="/x" />);
    expect(screen.getByText("Post more video")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("shows a placeholder while loading", () => {
    as("manager");
    state = { isLoading: true };
    render(<InsightsPanel path="/x" />);
    expect(screen.queryByText("No insights yet")).not.toBeInTheDocument();
  });
});
