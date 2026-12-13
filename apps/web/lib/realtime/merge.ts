import { TASK_STATUSES, type BoardData, type BoardFilters, type BoardTask } from "@/lib/queries/tasks";

const matches = (task: BoardTask, filters: BoardFilters) =>
  (!filters.client_id || task.client_id === filters.client_id) &&
  (!filters.assignee_id || task.assignee_id === filters.assignee_id) &&
  (!filters.priority || task.priority === filters.priority);

// The API lists cards column by column, top to bottom; the board relies on that order.
const byColumn = (a: BoardTask, b: BoardTask) =>
  TASK_STATUSES.indexOf(a.status) - TASK_STATUSES.indexOf(b.status) ||
  a.position - b.position ||
  a.id.localeCompare(b.id);

/**
 * Applies another window's change to one board view. A card is replaced only by a higher
 * `version`, so a late or repeated event never overwrites a newer card; a card that no longer
 * fits the view's filters leaves it, and one that now fits joins it.
 */
export function mergeCard(data: BoardData, task: BoardTask, filters: BoardFilters): BoardData {
  const held = data.items.find((t) => t.id === task.id);
  if (held && held.version >= task.version) return data;
  const others = data.items.filter((t) => t.id !== task.id);
  return { ...data, items: matches(task, filters) ? [...others, task].sort(byColumn) : others };
}

export function removeCard(data: BoardData, id: string): BoardData {
  return data.items.some((t) => t.id === id)
    ? { ...data, items: data.items.filter((t) => t.id !== id) }
    : data;
}
