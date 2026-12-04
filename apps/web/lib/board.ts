import type { BoardTask, TaskStatus } from "@/lib/queries/tasks";

export const COLUMNS: { status: TaskStatus; label: string }[] = [
  { status: "todo", label: "To do" },
  { status: "doing", label: "Doing" },
  { status: "review", label: "Review" },
  { status: "done", label: "Done" },
];

export const STATUS_LABEL: Record<TaskStatus, string> = {
  todo: "To do",
  doing: "Doing",
  review: "Review",
  done: "Done",
};

export const COLUMN_PREFIX = "column:";

/** Where a dragged card goes: a column, and the card it sits under (null: at the top). */
export type DropTarget = { status: TaskStatus; afterId: string | null };

const inColumn = (tasks: BoardTask[], status: TaskStatus) => tasks.filter((t) => t.status === status);

/**
 * Where a card dropped on `overId` lands. `overId` is a column ("column:doing") or another card.
 * Dropped on a column it goes to the bottom. Dropped on a card it takes that card's place:
 * moving down in the same column puts it after that card, anything else puts it before.
 * Returns null when the card would end up where it already is.
 */
export function dropTarget(
  tasks: BoardTask[],
  activeId: string,
  overId: string,
): DropTarget | null {
  const active = tasks.find((t) => t.id === activeId);
  if (!active) return null;

  let target: DropTarget;
  if (overId.startsWith(COLUMN_PREFIX)) {
    const status = overId.slice(COLUMN_PREFIX.length) as TaskStatus;
    const others = inColumn(tasks, status).filter((t) => t.id !== activeId);
    target = { status, afterId: others.at(-1)?.id ?? null };
  } else {
    const over = tasks.find((t) => t.id === overId);
    if (!over || over.id === active.id) return null;
    const column = inColumn(tasks, over.status);
    const others = column.filter((t) => t.id !== activeId);
    const movingDown =
      active.status === over.status &&
      column.findIndex((t) => t.id === activeId) < column.findIndex((t) => t.id === over.id);
    const at = others.findIndex((t) => t.id === over.id);
    target = {
      status: over.status,
      afterId: movingDown ? over.id : (others[at - 1]?.id ?? null),
    };
  }

  const column = inColumn(tasks, active.status);
  const before = column[column.findIndex((t) => t.id === activeId) - 1]?.id ?? null;
  return target.status === active.status && target.afterId === before ? null : target;
}

/** The list as it will be once the server accepts the move, so a card lands before the answer. */
export function applyMove(tasks: BoardTask[], id: string, target: DropTarget): BoardTask[] {
  const active = tasks.find((t) => t.id === id);
  if (!active) return tasks;
  const rest = tasks.filter((t) => t.id !== id);
  const moved = { ...active, status: target.status };
  let at: number;
  if (target.afterId) {
    at = rest.findIndex((t) => t.id === target.afterId) + 1;
  } else {
    const first = rest.findIndex((t) => t.status === target.status);
    at = first === -1 ? rest.length : first;
  }
  return [...rest.slice(0, at), moved, ...rest.slice(at)];
}

/** A due date before today on a card that is not done, for text as well as colour. */
export function isOverdue(task: BoardTask, today = new Date()): boolean {
  if (!task.due_date || task.status === "done") return false;
  const iso = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  return task.due_date < iso;
}
