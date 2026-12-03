"use client";

import { useState } from "react";
import { FormError } from "@/components/auth/auth-card";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/problem";
import type { Role } from "@/lib/auth/session-store";
import {
  useStrategyTasks,
  useUpdateTask,
  type Priority,
  type StrategyTask,
  type TaskPatch,
} from "@/lib/queries/strategy-items";

const PRIORITIES: Priority[] = ["p1", "p2", "p3", "p4"];
const ROLES: Role[] = ["admin", "manager", "member"];
const LABEL = "font-mono text-[11px] uppercase tracking-[0.14em] text-muted-foreground";

// The first and last day of "YYYY-MM", for the date field's limits.
function monthBounds(month: string) {
  const [year, number] = month.split("-").map(Number);
  const last = new Date(year, number, 0).getDate();
  return { min: `${month}-01`, max: `${month}-${String(last).padStart(2, "0")}` };
}

function TaskEditor({
  task,
  month,
  strategyId,
  onClose,
}: {
  task: StrategyTask;
  month: string;
  strategyId: string;
  onClose: () => void;
}) {
  const update = useUpdateTask(strategyId);
  const [title, setTitle] = useState(task.title);
  const [priority, setPriority] = useState<Priority>(task.priority);
  const [hours, setHours] = useState(String(task.effort_hours));
  const [role, setRole] = useState<Role>(task.suggested_role);
  const [due, setDue] = useState(task.due_date);
  const [error, setError] = useState<string | null>(null);
  const bounds = monthBounds(month);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    // Only what changed is sent, so the audit log records what the manager actually edited.
    const patch: TaskPatch = {};
    if (title.trim() !== task.title) patch.title = title.trim();
    if (priority !== task.priority) patch.priority = priority;
    if (Number(hours) !== task.effort_hours) patch.effort_hours = Number(hours);
    if (role !== task.suggested_role) patch.suggested_role = role;
    if (due !== task.due_date) patch.due_date = due;
    if (Object.keys(patch).length === 0) return onClose();
    try {
      await update.mutateAsync({ id: task.id, patch });
      onClose();
    } catch (err) {
      setError(
        err instanceof ApiError ? err.detail : "Something went wrong. Please try again.",
      );
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Edit task</DialogTitle>
          <DialogDescription>
            Fix what the model got wrong. The due date stays inside {month}.
          </DialogDescription>
        </DialogHeader>
        <form noValidate onSubmit={save} className="flex flex-col gap-4">
          <div className="flex flex-col gap-2">
            <Label htmlFor="task-title">Title</Label>
            <Input id="task-title" value={title} onChange={(e) => setTitle(e.target.value)} />
          </div>
          <div className="grid grid-cols-2 gap-4">
            <div className="flex flex-col gap-2">
              <Label htmlFor="task-priority">Priority</Label>
              <Select
                id="task-priority"
                value={priority}
                onChange={(e) => setPriority(e.target.value as Priority)}
              >
                {PRIORITIES.map((p) => (
                  <option key={p} value={p}>
                    {p.toUpperCase()}
                  </option>
                ))}
              </Select>
            </div>
            <div className="flex flex-col gap-2">
              <Label htmlFor="task-hours">Hours</Label>
              <Input
                id="task-hours"
                type="number"
                min={0.5}
                max={80}
                step={0.5}
                value={hours}
                onChange={(e) => setHours(e.target.value)}
              />
            </div>
            <div className="flex flex-col gap-2">
              <Label htmlFor="task-role">Suggested role</Label>
              <Select
                id="task-role"
                value={role}
                onChange={(e) => setRole(e.target.value as Role)}
              >
                {ROLES.map((r) => (
                  <option key={r} value={r}>
                    {r}
                  </option>
                ))}
              </Select>
            </div>
            <div className="flex flex-col gap-2">
              <Label htmlFor="task-due">Due date</Label>
              <Input
                id="task-due"
                type="date"
                min={bounds.min}
                max={bounds.max}
                value={due}
                onChange={(e) => setDue(e.target.value)}
              />
            </div>
          </div>
          <FormError message={error} />
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={update.isPending}>
              {update.isPending ? "Saving…" : "Save task"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/**
 * The tasks of one strategy version, grouped by priority. `canEdit` is cosmetic: the API
 * refuses edits from members and on a superseded version either way.
 */
export function StrategyTasks({
  strategyId,
  month,
  canEdit,
}: {
  strategyId: string;
  month: string;
  canEdit: boolean;
}) {
  const { data, isLoading, isError } = useStrategyTasks(strategyId);
  const [editing, setEditing] = useState<StrategyTask | null>(null);

  if (isLoading) return <Skeleton data-testid="tasks-skeleton" className="h-24 w-full" />;
  if (isError)
    return <p className="text-sm text-muted-foreground">Couldn&apos;t load the tasks.</p>;
  const tasks = data ?? [];
  const titleOf = new Map(tasks.map((t) => [t.id, t.title]));

  return (
    <section aria-labelledby="tasks-heading" className="flex flex-col gap-4">
      <h3 id="tasks-heading" className={LABEL}>
        Tasks
      </h3>
      {tasks.length === 0 ? (
        <p className="border-y py-6 text-sm text-muted-foreground">
          This version has no tasks. Versions made before tasks were added don&apos;t; regenerate
          the month to get them.
        </p>
      ) : (
        PRIORITIES.map((priority) => {
          const group = tasks.filter((t) => t.priority === priority);
          if (group.length === 0) return null;
          return (
            <div key={priority} role="group" aria-label={`${priority.toUpperCase()} tasks`}>
              <p className="mb-1 text-sm font-medium">{priority.toUpperCase()}</p>
              <ul className="divide-y border-y">
                {group.map((t) => (
                  <li key={t.id} className="flex items-start justify-between gap-4 py-3 text-sm">
                    <div className="flex flex-col gap-1">
                      <span className="font-medium">{t.title}</span>
                      <span className="text-muted-foreground">{t.description}</span>
                      <span className="text-xs text-muted-foreground">
                        {t.suggested_role} · {t.effort_hours} h · due {t.due_date}
                        {t.depends_on.length > 0 &&
                          ` · after ${t.depends_on.map((id) => titleOf.get(id) ?? "?").join(", ")}`}
                      </span>
                    </div>
                    {canEdit && (
                      <Button
                        variant="outline"
                        size="sm"
                        className="shrink-0 cursor-pointer"
                        aria-label={`Edit ${t.title}`}
                        onClick={() => setEditing(t)}
                      >
                        Edit
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          );
        })
      )}
      {editing && (
        <TaskEditor
          key={editing.id}
          task={editing}
          month={month}
          strategyId={strategyId}
          onClose={() => setEditing(null)}
        />
      )}
    </section>
  );
}
