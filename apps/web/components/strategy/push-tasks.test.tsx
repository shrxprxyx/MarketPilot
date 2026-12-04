import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { PushTasks } from "@/components/strategy/push-tasks";
import { ApiError } from "@/lib/api/problem";

let state: {
  isPending: boolean;
  isError: boolean;
  error: unknown;
  data?: { created: number; skipped: number };
};
const mutate = vi.fn();
vi.mock("@/lib/queries/tasks", () => ({
  usePushTasks: () => ({ ...state, mutate }),
}));

beforeEach(() => {
  mutate.mockReset();
  state = { isPending: false, isError: false, error: null };
});

describe("pushing a strategy's tasks to the board", () => {
  it("pushes this version when the button is pressed", async () => {
    render(<PushTasks strategyId="s1" />);
    await userEvent.click(screen.getByRole("button", { name: "Push tasks to board" }));
    expect(mutate).toHaveBeenCalledTimes(1);
  });

  it("disables the button while it works", () => {
    state.isPending = true;
    render(<PushTasks strategyId="s1" />);
    expect(screen.getByRole("button", { name: "Pushing…" })).toBeDisabled();
  });

  it("says how many cards were added and links to the board", () => {
    state.data = { created: 3, skipped: 0 };
    render(<PushTasks strategyId="s1" />);
    expect(screen.getByRole("status")).toHaveTextContent("3 cards added to the board.");
    expect(screen.getByRole("link", { name: "Open the board" })).toHaveAttribute("href", "/board");
  });

  it("says one card, not 1 cards", () => {
    state.data = { created: 1, skipped: 2 };
    render(<PushTasks strategyId="s1" />);
    expect(screen.getByRole("status")).toHaveTextContent("1 card added to the board.");
  });

  it("says when every task is already there", () => {
    state.data = { created: 0, skipped: 3 };
    render(<PushTasks strategyId="s1" />);
    expect(screen.getByRole("status")).toHaveTextContent("Every task is already on the board.");
  });

  it("shows the server's reason, or a plain one, when the push fails", () => {
    state.isError = true;
    state.error = new ApiError(409, "Conflict", "This version was superseded.");
    const { rerender } = render(<PushTasks strategyId="s1" />);
    expect(screen.getByRole("alert")).toHaveTextContent("This version was superseded.");
    state.error = new Error("network");
    rerender(<PushTasks strategyId="s2" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Could not push the tasks. Try again.");
  });
});
