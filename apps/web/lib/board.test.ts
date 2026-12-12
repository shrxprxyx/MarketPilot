import { applyMove, dropTarget, isOverdue } from "@/lib/board";
import type { BoardTask, TaskStatus } from "@/lib/queries/tasks";

const card = (id: string, status: TaskStatus, over: Partial<BoardTask> = {}): BoardTask => ({
  id,
  client_id: "c1",
  strategy_id: null,
  strategy_task_id: null,
  title: id,
  description: "",
  status,
  priority: "p3",
  assignee_id: null,
  due_date: null,
  effort_hours: null,
  position: 0,
  version: 1,
  started_at: null,
  completed_at: null,
  created_by: null,
  created_at: "",
  updated_at: "",
  links: [],
  ...over,
});

// To do: a b c. Doing: d e. Review and Done are empty.
const board = [
  card("a", "todo"),
  card("b", "todo"),
  card("c", "todo"),
  card("d", "doing"),
  card("e", "doing"),
];
const order = (tasks: BoardTask[], status: TaskStatus) =>
  tasks.filter((t) => t.status === status).map((t) => t.id);

describe("dropTarget", () => {
  it("puts a card dropped on an empty column in it", () => {
    expect(dropTarget(board, "a", "column:review")).toEqual({ status: "review", afterId: null });
  });

  it("puts a card dropped on a column at its bottom", () => {
    expect(dropTarget(board, "a", "column:doing")).toEqual({ status: "doing", afterId: "e" });
  });

  it("puts a card dropped on a card in another column before it", () => {
    expect(dropTarget(board, "a", "e")).toEqual({ status: "doing", afterId: "d" });
    expect(dropTarget(board, "a", "d")).toEqual({ status: "doing", afterId: null });
  });

  it("puts a card moved down its own column after the card it was dropped on", () => {
    expect(dropTarget(board, "a", "c")).toEqual({ status: "todo", afterId: "c" });
  });

  it("puts a card moved up its own column before the card it was dropped on", () => {
    expect(dropTarget(board, "c", "a")).toEqual({ status: "todo", afterId: null });
    expect(dropTarget(board, "c", "b")).toEqual({ status: "todo", afterId: "a" });
  });

  it("returns null when the card would stay where it is", () => {
    expect(dropTarget(board, "a", "a")).toBeNull();
    expect(dropTarget(board, "a", "b")).toEqual({ status: "todo", afterId: "b" });
    expect(dropTarget(board, "c", "column:todo")).toBeNull();
    expect(dropTarget(board, "b", "a")).toEqual({ status: "todo", afterId: null });
  });

  it("returns null for a card or drop it does not know", () => {
    expect(dropTarget(board, "zzz", "a")).toBeNull();
    expect(dropTarget(board, "a", "zzz")).toBeNull();
  });
});

describe("applyMove", () => {
  it("moves a card to another column under the card it follows", () => {
    const next = applyMove(board, "a", { status: "doing", afterId: "d" });
    expect(order(next, "todo")).toEqual(["b", "c"]);
    expect(order(next, "doing")).toEqual(["d", "a", "e"]);
  });

  it("moves a card to the top of a column", () => {
    const next = applyMove(board, "c", { status: "todo", afterId: null });
    expect(order(next, "todo")).toEqual(["c", "a", "b"]);
  });

  it("moves a card into an empty column", () => {
    const next = applyMove(board, "a", { status: "done", afterId: null });
    expect(order(next, "done")).toEqual(["a"]);
    expect(next.find((t) => t.id === "a")?.status).toBe("done");
  });

  it("leaves the list alone for an unknown card and does not change the original", () => {
    expect(applyMove(board, "zzz", { status: "done", afterId: null })).toBe(board);
    applyMove(board, "a", { status: "done", afterId: null });
    expect(board[0].status).toBe("todo");
  });
});

describe("isOverdue", () => {
  const today = new Date(2026, 11, 4);
  it("is true only for a past date on a card that is not done", () => {
    expect(isOverdue(card("a", "todo", { due_date: "2026-12-03" }), today)).toBe(true);
    expect(isOverdue(card("a", "todo", { due_date: "2026-12-04" }), today)).toBe(false);
    expect(isOverdue(card("a", "done", { due_date: "2026-12-03" }), today)).toBe(false);
    expect(isOverdue(card("a", "todo"), today)).toBe(false);
  });
});
