import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Board } from "@/components/board/board";
import { CardDialog } from "@/components/board/card-dialog";
import { ApiError } from "@/lib/api/problem";
import type { BoardTask } from "@/lib/queries/tasks";

// jsdom cannot drag, so dnd-kit is replaced by a stand-in that records what the board
// registers and lets a test end a drag where it likes. The real drag runs in a browser.
type DragEnd = { active: { id: string }; over: { id: string } | null };
let onDragEnd: ((e: DragEnd) => void) | undefined;
let accessibility:
  | { announcements: Record<string, (e: never) => string | undefined> }
  | undefined;
const draggables: string[] = [];
const droppables: string[] = [];
vi.mock("@dnd-kit/core", () => ({
  DndContext: (p: {
    children: React.ReactNode;
    onDragEnd: typeof onDragEnd;
    accessibility: typeof accessibility;
  }) => {
    onDragEnd = p.onDragEnd;
    accessibility = p.accessibility;
    return <>{p.children}</>;
  },
  DragOverlay: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  PointerSensor: class {},
  KeyboardSensor: class {},
  useSensor: () => ({}),
  useSensors: () => [],
  useDraggable: (a: { id: string }) => {
    draggables.push(a.id);
    return {
      attributes: {},
      listeners: {},
      setNodeRef: () => {},
      setActivatorNodeRef: () => {},
      isDragging: false,
    };
  },
  useDroppable: (a: { id: string }) => {
    droppables.push(a.id);
    return { setNodeRef: () => {}, isOver: false };
  },
}));

// The conversation under a card has its own tests.
vi.mock("@/components/board/comments", () => ({ Comments: () => null }));

// The dialog has its own tests; here it only says which cards it was opened for.
vi.mock("@/components/board/send-dialog", () => ({
  SendDialog: ({ tasks, onClose }: { tasks: { title: string }[]; onClose: () => void }) => (
    <div role="dialog" aria-label="Send to">
      {tasks.map((t) => t.title).join("|")}
      <button onClick={onClose}>Close send</button>
    </div>
  ),
}));

const toastError = vi.fn();
vi.mock("sonner", () => ({ toast: { error: (...a: unknown[]) => toastError(...a) } }));

const mutate = vi.fn();
const mutateAsync = vi.fn();
const createAsync = vi.fn();
vi.mock("@/lib/queries/tasks", async (orig) => ({
  ...(await orig<typeof import("@/lib/queries/tasks")>()),
  useUpdateBoardTask: () => ({ mutate, mutateAsync, isPending: false }),
  useCreateBoardTask: () => ({ mutateAsync: createAsync, isPending: false }),
  useDeleteBoardTask: () => ({ mutateAsync: vi.fn(), isPending: false }),
}));

const card = (id: string, status: BoardTask["status"], over: Partial<BoardTask> = {}): BoardTask => ({
  id,
  client_id: "c1",
  strategy_id: null,
  strategy_task_id: null,
  title: `Card ${id}`,
  description: "",
  status,
  priority: "p2",
  assignee_id: null,
  due_date: null,
  effort_hours: null,
  position: 1,
  version: 4,
  started_at: null,
  completed_at: null,
  created_by: null,
  created_at: "",
  updated_at: "",
  links: [],
  ...over,
});

const tasks = [
  card("a", "todo"),
  card("b", "todo", { assignee_id: "u1", due_date: "2020-01-01" }),
  card("c", "doing"),
];
const clients = [{ id: "c1", name: "Acme", website_url: null, industry: null, goals: null, status: "active" }];
const assignees = [{ user_id: "u1", email: "sam@x.test", role: "member" as const }];

const view = (canPlan = true, list = tasks) =>
  render(<Board tasks={list} clients={clients} assignees={assignees} filters={{}} canPlan={canPlan} />);
const drop = (id: string, over: string | null) =>
  act(async () => {
    onDragEnd?.({ active: { id }, over: over ? { id: over } : null });
  });

beforeEach(() => {
  mutate.mockReset();
  mutateAsync.mockReset();
  createAsync.mockReset();
  toastError.mockReset();
  draggables.length = 0;
  droppables.length = 0;
});

describe("the columns", () => {
  it("shows four named columns with their card counts and an empty note", () => {
    view();
    const todo = screen.getByRole("region", { name: /to do/i });
    expect(within(todo).getByText("2")).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: /doing/i })).getByText("1")).toBeInTheDocument();
    expect(screen.getAllByText("No cards")).toHaveLength(2); // Review and Done
    expect(screen.getByRole("region", { name: /review/i })).toBeInTheDocument();
  });

  it("makes every column and every card a drop target", () => {
    view();
    expect(new Set(droppables)).toEqual(
      new Set(["column:todo", "column:doing", "column:review", "column:done", "a", "b", "c"]),
    );
    expect(new Set(draggables)).toEqual(new Set(["a", "b", "c"]));
  });

  it("shows the client, the assignee, and an overdue date in words", () => {
    view();
    const b = screen.getByText("Card b").closest("li") as HTMLElement;
    expect(within(b).getByText("Acme")).toBeInTheDocument();
    expect(within(b).getByText("sam@x.test")).toBeInTheDocument();
    expect(within(b).getByText(/Overdue · 2020-01-01/)).toBeInTheDocument();
    const a = screen.getByText("Card a").closest("li") as HTMLElement;
    expect(within(a).getByText("Unassigned")).toBeInTheDocument();
    expect(within(a).queryByText(/Overdue/)).not.toBeInTheDocument();
  });

  it("gives each card a named grip and the screen reader its instructions", () => {
    view();
    expect(screen.getByRole("button", { name: "Move Card a" })).toBeInTheDocument();
    const announce = accessibility?.announcements;
    expect(announce?.onDragStart({ active: { id: "a" } } as never)).toBe("Picked up Card a.");
    expect(announce?.onDragEnd({ active: { id: "a" }, over: { id: "column:doing" } } as never)).toBe(
      "Dropped Card a on Doing.",
    );
    expect(announce?.onDragOver({ active: { id: "a" }, over: { id: "c" } } as never)).toBe(
      "Card a is over the card Card c.",
    );
    // A drag starts over the card itself, which must not replace "Picked up".
    expect(announce?.onDragOver({ active: { id: "a" }, over: { id: "a" } } as never)).toBeUndefined();
    expect(announce?.onDragOver({ active: { id: "a" }, over: null } as never)).toBeUndefined();
  });
});

describe("moving a card", () => {
  it("drops it under the card it was dropped after and sends the version it read", async () => {
    view();
    await drop("a", "column:doing");
    expect(mutate).toHaveBeenCalledTimes(1);
    const [vars] = mutate.mock.calls[0];
    expect(vars.task.id).toBe("a");
    expect(vars.task.version).toBe(4);
    expect(vars.patch).toEqual({ status: "doing", after_id: "c" });
    expect(vars.move).toEqual({ status: "doing", afterId: "c" });
  });

  it("does nothing for a drop where the card already is, or outside the board", async () => {
    view();
    await drop("a", "a");
    await drop("a", null);
    await drop("nope", "column:doing");
    expect(mutate).not.toHaveBeenCalled();
  });

  it("moves a card from its status select, to the bottom of that column", async () => {
    view();
    await userEvent.selectOptions(screen.getByLabelText("Status of Card a"), "doing");
    const [vars] = mutate.mock.calls[0];
    expect(vars.patch).toEqual({ status: "doing" });
    expect(vars.move).toEqual({ status: "doing", afterId: "c" });
  });

  it("says so when someone else changed the card first", async () => {
    view();
    await drop("a", "column:doing");
    const { onError } = mutate.mock.calls[0][1];
    onError(new ApiError(409, "Conflict", "This card was changed by someone else."));
    expect(toastError).toHaveBeenCalledWith(
      "Someone else changed that card. The board has been refreshed.",
    );
  });

  it("shows the server's reason for any other refusal, and a plain one for a crash", async () => {
    view();
    await drop("a", "column:doing");
    const { onError } = mutate.mock.calls[0][1];
    onError(new ApiError(403, "Forbidden", "Not allowed."));
    onError(new Error("network"));
    expect(toastError).toHaveBeenNthCalledWith(1, "Not allowed.");
    expect(toastError).toHaveBeenNthCalledWith(2, "Could not move the card. Try again.");
  });
});

describe("opening a card", () => {
  it("lets a manager change a field and sends only what changed with the version", async () => {
    mutateAsync.mockResolvedValue({});
    view(true);
    await userEvent.click(screen.getByRole("button", { name: "Card a" }));
    const title = screen.getByLabelText("Title");
    await userEvent.clear(title);
    await userEvent.type(title, "Renamed");
    await userEvent.click(screen.getByRole("button", { name: "Save card" }));
    expect(mutateAsync).toHaveBeenCalledWith({ task: expect.objectContaining({ id: "a", version: 4 }), patch: { title: "Renamed" } });
  });

  it("shows a member the details but lets them change only the status", async () => {
    mutateAsync.mockResolvedValue({});
    view(false);
    await userEvent.click(screen.getByRole("button", { name: "Card a" }));
    expect(screen.getByLabelText("Title")).toBeDisabled();
    expect(screen.getByLabelText("Assignee")).toBeDisabled();
    expect(screen.getByLabelText("Status")).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Delete" })).not.toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Status"), "review");
    await userEvent.click(screen.getByRole("button", { name: "Save card" }));
    expect(mutateAsync).toHaveBeenCalledWith({
      task: expect.objectContaining({ id: "a" }),
      patch: { status: "review" },
    });
  });

  it("shows the server's reason in the dialog when a save is refused", async () => {
    mutateAsync.mockRejectedValue(new ApiError(409, "Conflict", "This card was changed by someone else."));
    view(true);
    await userEvent.click(screen.getByRole("button", { name: "Card a" }));
    await userEvent.selectOptions(screen.getByLabelText("Priority"), "p1");
    await userEvent.click(screen.getByRole("button", { name: "Save card" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("changed by someone else");
  });

  it("asks twice before deleting", async () => {
    view(true);
    await userEvent.click(screen.getByRole("button", { name: "Card a" }));
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(screen.getByRole("button", { name: "Confirm delete" })).toBeInTheDocument();
  });
});

describe("a new card", () => {
  it("goes to the first client even when the client list arrives after the dialog opened", async () => {
    createAsync.mockResolvedValue({});
    const open = (list: typeof clients) => (
      <CardDialog task={null} canPlan clients={list} assignees={assignees} filters={{}} onClose={() => {}} />
    );
    const { rerender } = render(open([]));
    rerender(open(clients));
    await userEvent.type(screen.getByLabelText("Title"), "Fresh");
    await userEvent.click(screen.getByRole("button", { name: "Add card" }));
    expect(createAsync).toHaveBeenCalledWith(expect.objectContaining({ client_id: "c1", title: "Fresh" }));
  });
});


describe("sending cards to another tool", () => {
  it("shows a card's links as chips that open the other tool, only for web addresses", () => {
    view(true, [
      card("a", "todo", {
        links: [
          { provider: "trello", external_url: "https://trello.com/c/AbCd1234" },
          { provider: "asana", external_url: "javascript:alert(1)" },
        ],
      }),
    ]);
    const chip = screen.getByRole("link", { name: "Open Card a in Trello" });
    expect(chip).toHaveAttribute("href", "https://trello.com/c/AbCd1234");
    expect(chip).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.queryByRole("link", { name: /Asana/ })).not.toBeInTheDocument();
  });

  it("lets a member see the chip but not pick or send cards", () => {
    view(false, [card("a", "todo", { links: [{ provider: "trello", external_url: "https://trello.com/c/x" }] })]);
    expect(screen.getByRole("link", { name: "Open Card a in Trello" })).toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Send to…/ })).not.toBeInTheDocument();
  });

  it("sends one card from its own button", async () => {
    const user = userEvent.setup();
    view();
    await user.click(screen.getByRole("button", { name: "Send to… Card b" }));
    expect(screen.getByRole("dialog", { name: "Send to" })).toHaveTextContent("Card b");
    expect(screen.queryByRole("region", { name: "Selected cards" })).not.toBeInTheDocument();
  });

  it("sends the picked cards together, and clears the picks when the dialog closes", async () => {
    const user = userEvent.setup();
    view();
    await user.click(screen.getByRole("checkbox", { name: "Select Card a" }));
    await user.click(screen.getByRole("checkbox", { name: "Select Card c" }));
    const bar = screen.getByRole("region", { name: "Selected cards" });
    expect(within(bar).getByText("2 selected")).toBeInTheDocument();
    await user.click(within(bar).getByRole("button", { name: "Send to…" }));
    expect(screen.getByRole("dialog", { name: "Send to" })).toHaveTextContent("Card a|Card c");
    await user.click(screen.getByRole("button", { name: "Close send" }));
    expect(screen.queryByRole("region", { name: "Selected cards" })).not.toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Select Card a" })).not.toBeChecked();
  });

  it("keeps the selection bar pinned under the top bar, so it is in view after ticking cards further down", async () => {
    const user = userEvent.setup();
    view();
    await user.click(screen.getByRole("checkbox", { name: "Select Card a" }));
    expect(screen.getByRole("region", { name: "Selected cards" })).toHaveClass("sticky", "top-16");
  });

  it("clears the picks from the bar", async () => {
    const user = userEvent.setup();
    view();
    await user.click(screen.getByRole("checkbox", { name: "Select Card a" }));
    await user.click(screen.getByRole("button", { name: "Clear" }));
    expect(screen.queryByRole("region", { name: "Selected cards" })).not.toBeInTheDocument();
  });

  it("stops at 50 cards, saying why", async () => {
    const many = Array.from({ length: 51 }, (_, i) => card(`m${i}`, "todo"));
    view(true, many);
    // fireEvent: fifty-one simulated pointer clicks are slow enough to time out a loaded run.
    for (const c of many) fireEvent.click(screen.getByRole("checkbox", { name: `Select ${c.title}` }));
    const bar = screen.getByRole("region", { name: "Selected cards" });
    expect(within(bar).getByText("51 selected")).toBeInTheDocument();
    expect(within(bar).getByRole("button", { name: "Send to…" })).toBeDisabled();
    expect(within(bar).getByText("You can send up to 50 cards at a time.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Card m50" }));
    expect(within(bar).getByRole("button", { name: "Send to…" })).toBeEnabled();
  }, 30_000); // every click redraws fifty-one cards, which a busy machine can take a while over

  it("forgets a picked card that is no longer on the board", async () => {
    const user = userEvent.setup();
    const { rerender } = view();
    await user.click(screen.getByRole("checkbox", { name: "Select Card a" }));
    rerender(<Board tasks={tasks.slice(1)} clients={clients} assignees={assignees} filters={{}} canPlan />);
    expect(screen.queryByRole("region", { name: "Selected cards" })).not.toBeInTheDocument();
  });
});
