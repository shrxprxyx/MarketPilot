"use client";

import {
  DndContext,
  DragOverlay,
  KeyboardSensor,
  PointerSensor,
  useDroppable,
  useSensor,
  useSensors,
  type DragEndEvent,
} from "@dnd-kit/core";
import { useState } from "react";
import { toast } from "sonner";
import { CardDialog } from "@/components/board/card-dialog";
import { SendDialog } from "@/components/board/send-dialog";
import { TaskCard } from "@/components/board/task-card";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api/problem";
import { COLUMN_PREFIX, COLUMNS, STATUS_LABEL, dropTarget, type DropTarget } from "@/lib/board";
import type { Client } from "@/lib/queries/clients";
import { MAX_SEND } from "@/lib/queries/task-push";
import {
  useUpdateBoardTask,
  type Assignee,
  type BoardFilters,
  type CardPatch,
  type BoardTask,
  type TaskStatus,
} from "@/lib/queries/tasks";

function Column({
  status,
  count,
  children,
}: {
  status: TaskStatus;
  count: number;
  children: React.ReactNode;
}) {
  const { setNodeRef, isOver } = useDroppable({ id: `${COLUMN_PREFIX}${status}` });
  return (
    <section
      ref={setNodeRef}
      aria-labelledby={`column-${status}`}
      className={`flex w-72 shrink-0 snap-start flex-col gap-3 rounded-md border p-3 sm:w-auto sm:shrink sm:flex-1 ${
        isOver ? "bg-muted" : "bg-muted/30"
      }`}
    >
      <h2 id={`column-${status}`} className="flex items-baseline justify-between text-sm font-medium">
        {STATUS_LABEL[status]}
        <span className="font-mono text-xs text-muted-foreground">{count}</span>
      </h2>
      {children}
    </section>
  );
}

/**
 * The four columns. A card moves by dragging its grip (pointer, or Space and the arrow keys),
 * or with the status select on the card. A move shows at once and is undone if the API refuses
 * it; a stale card (409) reloads the board with the other person's change.
 */
export function Board({
  tasks,
  clients,
  assignees,
  filters,
  canPlan,
  initialOpenId = null,
  onCardClosed,
}: {
  tasks: BoardTask[];
  clients: Client[];
  assignees: Assignee[];
  filters: BoardFilters;
  canPlan: boolean;
  /** A card to open straight away, from a notification link. */
  initialOpenId?: string | null;
  onCardClosed?: () => void;
}) {
  const update = useUpdateBoardTask(filters);
  const [open, setOpen] = useState<BoardTask | null>(
    () => tasks.find((t) => t.id === initialOpenId) ?? null,
  );
  const [dragging, setDragging] = useState<BoardTask | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [sending, setSending] = useState<BoardTask[] | null>(null);
  // Only cards still on the board count: one that was moved away or deleted drops out.
  const chosen = tasks.filter((t) => selected.has(t.id));
  // A small distance keeps a plain click on the card from starting a drag.
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor),
  );
  const clientName = new Map(clients.map((c) => [c.id, c.name]));
  const assigneeName = new Map(assignees.map((a) => [a.user_id, a.email]));
  const titleOf = (id: unknown) => tasks.find((t) => t.id === id)?.title ?? "card";
  const placeOf = (id: unknown) =>
    typeof id === "string" && id.startsWith(COLUMN_PREFIX)
      ? STATUS_LABEL[id.slice(COLUMN_PREFIX.length) as TaskStatus]
      : `the card ${titleOf(id)}`;

  // `bottom`: the status select names a column, not a place in it, so the API puts the card last.
  function move(task: BoardTask, target: DropTarget, bottom = false) {
    const patch: CardPatch = bottom
      ? { status: target.status }
      : { status: target.status, after_id: target.afterId };
    update.mutate(
      { task, patch, move: target },
      {
        onError: (error) =>
          toast.error(
            error instanceof ApiError && error.status === 409
              ? "Someone else changed that card. The board has been refreshed."
              : error instanceof ApiError
                ? error.detail
                : "Could not move the card. Try again.",
          ),
      },
    );
  }

  function drop({ active, over }: DragEndEvent) {
    setDragging(null);
    const task = tasks.find((t) => t.id === active.id);
    const target = task && over ? dropTarget(tasks, task.id, String(over.id)) : null;
    if (task && target) move(task, target);
  }

  return (
    <>
      {canPlan && chosen.length > 0 && (
        // Stays in view under the top bar (h-16), so it is still there after ticking cards further down.
        <div role="region" aria-label="Selected cards" className="sticky top-16 z-20 mb-3 flex flex-wrap items-center gap-3 rounded-md border bg-background px-3 py-2 text-sm shadow-sm">
          <span aria-live="polite">{chosen.length} selected</span>
          <Button size="sm" disabled={chosen.length > MAX_SEND} onClick={() => setSending(chosen)}>
            Send to…
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setSelected(new Set())}>
            Clear
          </Button>
          {chosen.length > MAX_SEND && (
            <span className="text-destructive">You can send up to {MAX_SEND} cards at a time.</span>
          )}
        </div>
      )}
      <DndContext
        sensors={sensors}
        accessibility={{
          screenReaderInstructions: {
            draggable:
              "Press Space to pick up this card, the arrow keys to move it, and Space to drop it. Or change its status in the card.",
          },
          announcements: {
            onDragStart: ({ active }) => `Picked up ${titleOf(active.id)}.`,
            // A drag starts over the card itself; announcing that would replace "Picked up".
            onDragOver: ({ active, over }) =>
              over && over.id !== active.id
                ? `${titleOf(active.id)} is over ${placeOf(over.id)}.`
                : undefined,
            onDragEnd: ({ active, over }) =>
              over ? `Dropped ${titleOf(active.id)} on ${placeOf(over.id)}.` : "Dropped outside the board.",
            onDragCancel: ({ active }) => `Moving ${titleOf(active.id)} was cancelled.`,
          },
        }}
        onDragStart={({ active }) => setDragging(tasks.find((t) => t.id === active.id) ?? null)}
        onDragEnd={drop}
        onDragCancel={() => setDragging(null)}
      >
        {/* Focusable, so the keyboard can scroll the columns even when there is no card to focus. */}
        <div
          role="group"
          aria-label="Board columns"
          tabIndex={0}
          className="-mx-4 flex snap-x gap-4 overflow-x-auto px-4 pb-2 focus-visible:outline-2 focus-visible:outline-ring sm:mx-0 sm:px-0"
        >
          {COLUMNS.map(({ status }) => {
            const cards = tasks.filter((t) => t.status === status);
            return (
              <Column key={status} status={status} count={cards.length}>
                {cards.length === 0 ? (
                  <p className="py-4 text-center text-xs text-muted-foreground">No cards</p>
                ) : (
                  <ul className="flex flex-col gap-2">
                    {cards.map((task) => (
                      <TaskCard
                        key={task.id}
                        task={task}
                        clientName={clientName.get(task.client_id) ?? "Unknown client"}
                        assigneeName={task.assignee_id ? (assigneeName.get(task.assignee_id) ?? "Former member") : null}
                        canPlan={canPlan}
                        selected={selected.has(task.id)}
                        onSelect={(on) =>
                          setSelected((s) => {
                            const next = new Set(s);
                            if (on) next.add(task.id);
                            else next.delete(task.id);
                            return next;
                          })
                        }
                        onSend={() => setSending([task])}
                        onOpen={() => setOpen(task)}
                        onStatus={(status) => {
                          const target = dropTarget(tasks, task.id, `${COLUMN_PREFIX}${status}`);
                          if (target) move(task, target, true);
                        }}
                      />
                    ))}
                  </ul>
                )}
              </Column>
            );
          })}
        </div>
        {/* Drawn above the page, so the scrolling columns cannot clip the card being dragged. */}
        <DragOverlay>
          {dragging && (
            <div className="rounded-md border bg-background p-3 text-sm font-medium shadow-md">
              {dragging.title}
            </div>
          )}
        </DragOverlay>
      </DndContext>
      {sending && (
        <SendDialog
          tasks={sending}
          onClose={() => {
            setSending(null);
            setSelected(new Set());
          }}
        />
      )}
      {open && (
        <CardDialog
          key={`${open.id}-${open.version}`}
          task={tasks.find((t) => t.id === open.id) ?? open}
          canPlan={canPlan}
          clients={clients}
          assignees={assignees}
          filters={filters}
          onClose={() => {
            setOpen(null);
            onCardClosed?.();
          }}
        />
      )}
    </>
  );
}
