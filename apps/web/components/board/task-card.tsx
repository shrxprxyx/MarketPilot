"use client";

import { useDraggable, useDroppable } from "@dnd-kit/core";
import { GripVertical, Send } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";
import { COLUMNS, isOverdue } from "@/lib/board";
import type { BoardTask, TaskStatus } from "@/lib/queries/tasks";

const TOOL_NAME = { trello: "Trello", asana: "Asana" } as const;

/**
 * One card. The grip is the only drag handle, so Enter or Space on the title opens the card
 * and Space on the grip picks it up (dnd-kit only starts a keyboard drag from its handle).
 * The status select is the way to move a card without dragging.
 */
export function TaskCard({
  task,
  clientName,
  assigneeName,
  canPlan,
  selected,
  onSelect,
  onSend,
  onOpen,
  onStatus,
}: {
  task: BoardTask;
  clientName: string;
  assigneeName: string | null;
  /** Admins and managers can pick cards and send them to Trello or Asana. */
  canPlan: boolean;
  selected: boolean;
  onSelect: (on: boolean) => void;
  onSend: () => void;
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
        {canPlan && (
          <input
            type="checkbox"
            aria-label={`Select ${task.title}`}
            className="mt-1 size-4 cursor-pointer"
            checked={selected}
            onChange={(e) => onSelect(e.target.checked)}
          />
        )}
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
      {(task.links.length > 0 || canPlan) && (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          {task.links
            .filter((l) => /^https:\/\/\S+$/.test(l.external_url)) // only a web address is a link
            .map((l) => (
              <a
                key={l.provider}
                href={l.external_url}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={`Open ${task.title} in ${TOOL_NAME[l.provider]}`}
                className="rounded-full border px-2 py-0.5 hover:bg-muted"
              >
                {TOOL_NAME[l.provider]}
              </a>
            ))}
          {canPlan && (
            <Button
              type="button"
              variant="ghost"
              size="xs"
              aria-label={`Send to… ${task.title}`} // starts with the visible text, as accessibility checks require
              onClick={onSend}
              className="ml-auto"
            >
              <Send aria-hidden /> Send to…
            </Button>
          )}
        </div>
      )}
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
