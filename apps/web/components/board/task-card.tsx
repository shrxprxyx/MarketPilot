"use client";

import { useDraggable, useDroppable } from "@dnd-kit/core";
import { GripVertical } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Select } from "@/components/ui/select";
import { COLUMNS, isOverdue } from "@/lib/board";
import type { BoardTask, TaskStatus } from "@/lib/queries/tasks";

/**
 * One card. The grip is the only drag handle, so Enter or Space on the title opens the card
 * and Space on the grip picks it up (dnd-kit only starts a keyboard drag from its handle).
 * The status select is the way to move a card without dragging.
 */
export function TaskCard({
  task,
  clientName,
  assigneeName,
  onOpen,
  onStatus,
}: {
  task: BoardTask;
  clientName: string;
  assigneeName: string | null;
  onOpen: () => void;
  onStatus: (status: TaskStatus) => void;
}) {
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, isDragging } = useDraggable({
    id: task.id,
  });
  const { setNodeRef: setDropRef, isOver } = useDroppable({ id: task.id });
  const overdue = isOverdue(task);
  return (
    <li
      ref={(node) => {
        setNodeRef(node);
        setDropRef(node);
      }}
      className={`flex flex-col gap-2 rounded-md border bg-background p-3 ${
        isDragging ? "opacity-40" : ""
      } ${isOver ? "ring-2 ring-ring" : ""}`}
    >
      <div className="flex items-start gap-2">
        <button
          type="button"
          ref={setActivatorNodeRef}
          {...listeners}
          {...attributes}
          aria-label={`Move ${task.title}`}
          className="mt-0.5 cursor-grab touch-none rounded p-0.5 text-muted-foreground hover:bg-muted"
        >
          <GripVertical aria-hidden className="size-4" />
        </button>
        <button
          type="button"
          onClick={onOpen}
          className="min-w-0 flex-1 text-left text-sm font-medium hover:underline"
        >
          {task.title}
        </button>
        <Badge variant="outline" aria-label={`Priority ${task.priority}`}>
          {task.priority.toUpperCase()}
        </Badge>
      </div>
      <p className="text-xs text-muted-foreground">{clientName}</p>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
        <span>{assigneeName ?? "Unassigned"}</span>
        {task.due_date && (
          <span className={overdue ? "font-medium text-destructive" : ""}>
            {overdue ? "Overdue · " : "Due "}
            {task.due_date}
          </span>
        )}
      </div>
      <Select
        aria-label={`Status of ${task.title}`}
        className="h-9 text-xs"
        value={task.status}
        onChange={(e) => onStatus(e.target.value as TaskStatus)}
      >
        {COLUMNS.map((c) => (
          <option key={c.status} value={c.status}>
            {c.label}
          </option>
        ))}
      </Select>
    </li>
  );
}
