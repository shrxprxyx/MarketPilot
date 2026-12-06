import { render, screen, within } from "@testing-library/react";
import { ProgressCard } from "@/components/analytics/progress-card";
import { ApiError } from "@/lib/api/problem";
import type { Progress } from "@/lib/queries/analytics";

let result: { data?: Progress; error?: unknown; isLoading: boolean; isError: boolean };
vi.mock("@/lib/queries/analytics", () => ({ useProgress: () => result }));

const days = ["2026-02-01", "2026-02-02", "2026-02-03"];
const progress: Progress = {
  client_id: "c1", month: "2026-02", strategy_id: "s1", strategy_status: "approved", cards: 4,
  by_status: { todo: 1, doing: 1, review: 0, done: 2 },
  completion_percent: 0.5, completion_hours_percent: null,
  burndown: days.map((day, i) => ({
    day, remaining_cards: 4 - i, remaining_hours: 0, ideal_cards: 4 - i * 2,
  })),
};

it("prints the completion beside the ring and the counts as text", () => {
  result = { data: progress, isLoading: false, isError: false };
  render(<ProgressCard clientId="c1" month="2026-02" />);
  expect(screen.getByRole("img", { name: "Completion 50%" })).toBeInTheDocument();
  expect(screen.getByText("2 of 4")).toBeInTheDocument();
  expect(screen.getByText("No data")).toBeInTheDocument(); // hours share with no hours
});

it("gives the burndown a summary label and a table with one row per day", () => {
  result = { data: progress, isLoading: false, isError: false };
  render(<ProgressCard clientId="c1" month="2026-02" />);
  expect(screen.getByRole("img", { name: /2 cards remaining on 2026-02-03/ })).toBeInTheDocument();
  const table = screen.getByRole("table", { hidden: true });
  expect(within(table).getAllByRole("row", { hidden: true })).toHaveLength(days.length + 1);
});

it("draws an empty ring with No data when nothing was pushed", () => {
  result = {
    data: { ...progress, cards: 0, completion_percent: null }, isLoading: false, isError: false,
  };
  render(<ProgressCard clientId="c1" month="2026-02" />);
  expect(screen.getByRole("img", { name: "Completion No data" })).toBeInTheDocument();
});

it("explains a 404 as no strategy, not as a failure", () => {
  result = { error: new ApiError(404, "Not found", "x"), isLoading: false, isError: true };
  render(<ProgressCard clientId="c1" month="2026-02" />);
  expect(screen.getByText(/No strategy with cards/)).toBeInTheDocument();
});

it("shows a skeleton and a plain error", () => {
  result = { isLoading: true, isError: false };
  const { rerender } = render(<ProgressCard clientId="c1" month="2026-02" />);
  expect(screen.getByTestId("progress-skeleton")).toBeInTheDocument();
  result = { error: new ApiError(500, "x", "x"), isLoading: false, isError: true };
  rerender(<ProgressCard clientId="c1" month="2026-02" />);
  expect(screen.getByText(/Couldn't load the progress/)).toBeInTheDocument();
});
