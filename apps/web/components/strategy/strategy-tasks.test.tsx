import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrategyTasks } from "@/components/strategy/strategy-tasks";
import { ApiError } from "@/lib/api/problem";

const task = (over = {}) => ({
  id: "t1",
  strategy_id: "s1",
  position: 0,
  title: "Write the launch email",
  description: "Draft and schedule it.",
  priority: "p2",
  effort_hours: 3,
  suggested_role: "member",
  due_date: "2026-12-05",
  depends_on: [] as string[],
  ...over,
});

let state: { data?: unknown[]; isLoading: boolean; isError: boolean };
const update = vi.fn();
vi.mock("@/lib/queries/strategy-items", () => ({
  useStrategyTasks: () => state,
  useUpdateTask: () => ({ mutateAsync: (...a: unknown[]) => update(...a), isPending: false }),
}));

beforeEach(() => {
  state = {
    data: [
      task(),
      task({ id: "t2", position: 1, title: "Review results", priority: "p1", depends_on: ["t1"] }),
      task({ id: "t3", position: 2, title: "Plan the next month", priority: "p4" }),
    ],
    isLoading: false,
    isError: false,
  };
  update.mockReset();
});

const view = (canEdit = true) =>
  render(<StrategyTasks strategyId="s1" month="2026-12" canEdit={canEdit} />);

describe("task list", () => {
  it("groups tasks by priority, highest first, skipping empty groups", () => {
    view();
    const groups = screen.getAllByRole("group").map((g) => g.getAttribute("aria-label"));
    expect(groups).toEqual(["P1 tasks", "P2 tasks", "P4 tasks"]);
    expect(within(screen.getByRole("group", { name: "P1 tasks" })).getByText("Review results"))
      .toBeInTheDocument();
  });

  it("shows role, hours, due date and what a task waits for", () => {
    view();
    const p2 = within(screen.getByRole("group", { name: "P2 tasks" }));
    expect(p2.getByText(/member · 3 h · due 2026-12-05$/)).toBeInTheDocument();
    const p1 = within(screen.getByRole("group", { name: "P1 tasks" }));
    expect(p1.getByText(/due 2026-12-05 · after Write the launch email/)).toBeInTheDocument();
  });

  it("shows loading, error and empty states", () => {
    state = { isLoading: true, isError: false };
    const { rerender } = view();
    expect(screen.getByTestId("tasks-skeleton")).toBeInTheDocument();
    state = { isLoading: false, isError: true };
    rerender(<StrategyTasks strategyId="s1" month="2026-12" canEdit />);
    expect(screen.getByText(/couldn.t load the tasks/i)).toBeInTheDocument();
    state = { data: [], isLoading: false, isError: false };
    rerender(<StrategyTasks strategyId="s1" month="2026-12" canEdit />);
    expect(screen.getByText(/this version has no tasks/i)).toBeInTheDocument();
  });

  it("offers Edit only when editing is allowed", () => {
    const { unmount } = view(true);
    expect(screen.getAllByRole("button", { name: /^Edit / })).toHaveLength(3);
    unmount();
    view(false);
    expect(screen.queryByRole("button", { name: /^Edit / })).not.toBeInTheDocument();
  });
});

describe("editing a task", () => {
  const open = async () =>
    userEvent.click(screen.getByRole("button", { name: "Edit Write the launch email" }));

  it("sends only the fields that changed, then closes", async () => {
    update.mockResolvedValue({});
    view();
    await open();
    const title = screen.getByLabelText("Title");
    await userEvent.clear(title);
    await userEvent.type(title, "  Send the launch email ");
    await userEvent.selectOptions(screen.getByLabelText("Priority"), "p1");
    await userEvent.click(screen.getByRole("button", { name: "Save task" }));
    expect(update).toHaveBeenCalledWith({
      id: "t1",
      patch: { title: "Send the launch email", priority: "p1" },
    });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("keeps the date field inside the strategy month", async () => {
    view();
    await open();
    const due = screen.getByLabelText("Due date");
    expect(due).toHaveAttribute("min", "2026-12-01");
    expect(due).toHaveAttribute("max", "2026-12-31");
  });

  it("closes without a request when nothing changed", async () => {
    view();
    await open();
    await userEvent.click(screen.getByRole("button", { name: "Save task" }));
    expect(update).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("shows the server's reason and stays open when the edit is refused", async () => {
    update.mockRejectedValue(new ApiError(409, "Conflict", "This version was superseded."));
    view();
    await open();
    await userEvent.selectOptions(screen.getByLabelText("Priority"), "p3");
    await userEvent.click(screen.getByRole("button", { name: "Save task" }));
    expect(await screen.findByText("This version was superseded.")).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });
});
