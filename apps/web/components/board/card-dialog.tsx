"use client";

import { useState } from "react";
import { FormError } from "@/components/auth/auth-card";
import { Comments } from "@/components/board/comments";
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
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api/problem";
import { STATUS_LABEL } from "@/lib/board";
import type { Client } from "@/lib/queries/clients";
import type { Priority } from "@/lib/queries/strategy-items";
import {
  TASK_STATUSES,
  useCreateBoardTask,
  useDeleteBoardTask,
  useUpdateBoardTask,
  type Assignee,
  type BoardFilters,
  type BoardTask,
  type CardPatch,
  type TaskStatus,
} from "@/lib/queries/tasks";

const PRIORITIES: Priority[] = ["p1", "p2", "p3", "p4"];
const message = (e: unknown) =>
  e instanceof ApiError ? e.detail : "Something went wrong. Please try again.";

/**
 * Opens a card (`task`) or makes a new one (`task` null). Admins and managers edit every field;
 * a member sees the details and can only change the status. The API enforces both.
 */
export function CardDialog({
  task,
  canPlan,
  clients,
  assignees,
  filters,
  onClose,
}: {
  task: BoardTask | null;
  canPlan: boolean;
  clients: Client[];
  assignees: Assignee[];
  filters: BoardFilters;
  onClose: () => void;
}) {
  const update = useUpdateBoardTask(filters);
  const create = useCreateBoardTask();
  const remove = useDeleteBoardTask();
  const [title, setTitle] = useState(task?.title ?? "");
  const [description, setDescription] = useState(task?.description ?? "");
  // The client list can arrive after the dialog opens, so "nothing chosen" means the first one.
  const [chosenClient, setClientId] = useState(task?.client_id ?? filters.client_id ?? "");
  const clientId = chosenClient || clients[0]?.id || "";
  const [priority, setPriority] = useState<Priority>(task?.priority ?? "p3");
  const [assignee, setAssignee] = useState(task?.assignee_id ?? "");
  const [due, setDue] = useState(task?.due_date ?? "");
  const [hours, setHours] = useState(task?.effort_hours?.toString() ?? "");
  const [status, setStatus] = useState<TaskStatus>(task?.status ?? "todo");
  const [error, setError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const busy = update.isPending || create.isPending || remove.isPending;

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (!task) {
      if (!title.trim()) return setError("Give the card a title.");
      try {
        await create.mutateAsync({
          client_id: clientId,
          title: title.trim(),
          description,
          priority,
          assignee_id: assignee || null,
          due_date: due || null,
          effort_hours: hours ? Number(hours) : null,
        });
        onClose();
      } catch (err) {
        setError(message(err));
      }
      return;
    }
    // Only what changed is sent, so the audit log can tell an assignment from a status change.
    const patch: CardPatch = {};
    if (canPlan) {
      if (title.trim() !== task.title) patch.title = title.trim();
      if (description !== task.description) patch.description = description;
      if (priority !== task.priority) patch.priority = priority;
      if ((assignee || null) !== task.assignee_id) patch.assignee_id = assignee || null;
      if ((due || null) !== task.due_date) patch.due_date = due || null;
      const h = hours ? Number(hours) : null;
      if (h !== task.effort_hours) patch.effort_hours = h;
    }
    if (status !== task.status) patch.status = status;
    if (Object.keys(patch).length === 0) return onClose();
    try {
      await update.mutateAsync({ task, patch });
      onClose();
    } catch (err) {
      setError(message(err));
    }
  }

  async function del() {
    if (!task) return;
    try {
      await remove.mutateAsync(task.id);
      onClose();
    } catch (err) {
      setError(message(err));
    }
  }

  const readOnly = !!task && !canPlan;
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{!task ? "New card" : canPlan ? "Edit card" : "Card"}</DialogTitle>
          <DialogDescription>
            {task?.strategy_id ? "Made from a strategy task." : "A card made by hand."}
          </DialogDescription>
        </DialogHeader>
        <form noValidate onSubmit={save} className="flex flex-col gap-4">
          <div className="flex flex-col gap-2">
            <Label htmlFor="card-title">Title</Label>
            <Input
              id="card-title"
              value={title}
              disabled={readOnly}
              onChange={(e) => setTitle(e.target.value)}
            />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="card-description">Description</Label>
            <Textarea
              id="card-description"
              value={description}
              disabled={readOnly}
              onChange={(e) => setDescription(e.target.value)}
            />
          </div>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            {!task && (
              <div className="flex flex-col gap-2">
                <Label htmlFor="card-client">Client</Label>
                <Select id="card-client" value={clientId} onChange={(e) => setClientId(e.target.value)}>
                  {clients.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </Select>
              </div>
            )}
            {task && (
              <div className="flex flex-col gap-2">
                <Label htmlFor="card-status">Status</Label>
                <Select
                  id="card-status"
                  value={status}
                  onChange={(e) => setStatus(e.target.value as TaskStatus)}
                >
                  {TASK_STATUSES.map((s) => (
                    <option key={s} value={s}>
                      {STATUS_LABEL[s]}
                    </option>
                  ))}
                </Select>
              </div>
            )}
            <div className="flex flex-col gap-2">
              <Label htmlFor="card-priority">Priority</Label>
              <Select
                id="card-priority"
                value={priority}
                disabled={readOnly}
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
              <Label htmlFor="card-assignee">Assignee</Label>
              <Select
                id="card-assignee"
                value={assignee}
                disabled={readOnly}
                onChange={(e) => setAssignee(e.target.value)}
              >
                <option value="">Unassigned</option>
                {assignees.map((a) => (
                  <option key={a.user_id} value={a.user_id}>
                    {a.email}
                  </option>
                ))}
              </Select>
            </div>
            <div className="flex flex-col gap-2">
              <Label htmlFor="card-due">Due date</Label>
              <Input
                id="card-due"
                type="date"
                value={due}
                disabled={readOnly}
                onChange={(e) => setDue(e.target.value)}
              />
            </div>
            <div className="flex flex-col gap-2">
              <Label htmlFor="card-hours">Effort (hours)</Label>
              <Input
                id="card-hours"
                type="number"
                min={0}
                step={0.5}
                value={hours}
                disabled={readOnly}
                onChange={(e) => setHours(e.target.value)}
              />
            </div>
          </div>
          <FormError message={error} />
          <DialogFooter>
            {task && canPlan && (
              <Button
                type="button"
                variant="outline"
                className="sm:mr-auto"
                disabled={busy}
                onClick={() => (confirmDelete ? del() : setConfirmDelete(true))}
              >
                {confirmDelete ? "Confirm delete" : "Delete"}
              </Button>
            )}
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy}>
              {busy ? "Saving…" : task ? "Save card" : "Add card"}
            </Button>
          </DialogFooter>
        </form>
        {task && <Comments taskId={task.id} people={assignees} canModerate={canPlan} />}
      </DialogContent>
    </Dialog>
  );
}
