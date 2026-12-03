"use client";

import {
  DndContext,
  DragOverlay,
  PointerSensor,
  useDraggable,
  useDroppable,
  useSensor,
  useSensors,
  type DragEndEvent,
} from "@dnd-kit/core";
import Link from "next/link";
import { useRouter } from "next/navigation";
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
import { monthBounds, monthWeeks } from "@/lib/month";
import { PLATFORM_LABELS, useGenerateContent, type SocialPlatform } from "@/lib/queries/content";
import {
  CHANNELS,
  ITEM_STATUSES,
  useStrategyCalendar,
  useUpdateCalendarItem,
  type CalendarChannel,
  type CalendarItem,
  type CalendarPatch,
  type ItemStatus,
} from "@/lib/queries/strategy-items";

const LABEL = "font-mono text-[11px] uppercase tracking-[0.14em] text-muted-foreground";
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

const dayName = (month: string, day: number) => {
  const [year, number] = month.split("-").map(Number);
  return new Date(year, number - 1, day).toLocaleDateString("en-US", {
    month: "long",
    day: "numeric",
  });
};

/** Writes the item as a piece of content (FR-CON-06), open to every role that can read it. */
function WriteThis({
  item,
  clientId,
  strategyId,
  onClose,
}: {
  item: CalendarItem;
  clientId: string;
  strategyId: string;
  onClose: () => void;
}) {
  const router = useRouter();
  const generate = useGenerateContent(clientId, strategyId);
  const [madeId, setMadeId] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState<{ status: number; detail: string } | null>(null);

  // Email has no content type yet; the API refuses it, so the button is not offered.
  if (item.channel === "email") {
    return (
      <p className="text-sm text-muted-foreground">Email items can&apos;t be written here yet.</p>
    );
  }
  const kind =
    item.channel === "blog"
      ? "blog post"
      : `${PLATFORM_LABELS[item.channel as SocialPlatform]} post`;

  async function write() {
    setError(null);
    setMadeId(null);
    setCancelling(false);
    try {
      const made = await generate.mutateAsync({ calendar_item_id: item.id });
      setMadeId(made.id);
    } catch (e) {
      setError(
        e instanceof ApiError
          ? { status: e.status, detail: e.detail }
          : { status: 0, detail: "Something went wrong. Please try again." },
      );
    }
  }

  async function stop() {
    setCancelling(true);
    try {
      await generate.cancel();
    } catch {
      setCancelling(false); // the job may have just finished; its own result shows next
    }
  }

  return (
    <div className="flex flex-col gap-2 border-t pt-3">
      <div className="flex flex-wrap items-center gap-3">
        <Button type="button" disabled={generate.isPending} onClick={write}>
          {generate.isPending ? "Writing…" : `Write this ${kind}`}
        </Button>
        {generate.isPending && (
          <Button type="button" variant="outline" disabled={cancelling} onClick={stop}>
            {cancelling ? "Stopping…" : "Stop writing"}
          </Button>
        )}
        {madeId && (
          <Button
            type="button"
            variant="outline"
            onClick={() => {
              onClose();
              router.push(`/clients/${clientId}?tab=content&piece=${madeId}`);
            }}
          >
            Open the draft
          </Button>
        )}
      </div>
      <div role="status" className="text-sm text-muted-foreground">
        {generate.isPending &&
          (generate.progress
            ? `${generate.progress.message ?? "Working"} (${generate.progress.progress}%)`
            : "Writing the draft. A blog post can take up to a minute.")}
        {madeId && "Draft ready. It is in the Content tab."}
      </div>
      {error && (
        <div className="flex flex-col gap-2">
          <FormError message={error.detail} />
          {error.status === 409 && (
            <Link
              href="/settings/ai"
              className="w-fit text-sm underline underline-offset-4 hover:text-foreground"
            >
              Open AI models
            </Link>
          )}
        </div>
      )}
    </div>
  );
}

function ItemDialog({
  item,
  month,
  clientId,
  strategyId,
  canEdit,
  onClose,
}: {
  item: CalendarItem;
  month: string;
  clientId: string;
  strategyId: string;
  canEdit: boolean;
  onClose: () => void;
}) {
  const update = useUpdateCalendarItem(strategyId);
  const [date, setDate] = useState(item.publish_date);
  const [channel, setChannel] = useState<CalendarChannel>(item.channel);
  const [topic, setTopic] = useState(item.topic);
  const [status, setStatus] = useState<ItemStatus>(item.status);
  const [error, setError] = useState<string | null>(null);
  const bounds = monthBounds(month);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    // Only what changed is sent, so the audit log tells a move from an edit.
    const patch: CalendarPatch = {};
    if (date !== item.publish_date) patch.publish_date = date;
    if (channel !== item.channel) patch.channel = channel;
    if (topic.trim() !== item.topic) patch.topic = topic.trim();
    if (status !== item.status) patch.status = status;
    if (Object.keys(patch).length === 0) return onClose();
    try {
      await update.mutateAsync({ id: item.id, patch });
      onClose();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Something went wrong. Please try again.");
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{canEdit ? "Edit calendar item" : "Calendar item"}</DialogTitle>
          <DialogDescription>
            {item.format} for {item.funnel_stage} · keyword {item.target_keyword}
          </DialogDescription>
        </DialogHeader>
        <p className="text-sm">
          <span className="text-muted-foreground">Call to action: </span>
          {item.call_to_action}
        </p>
        <WriteThis item={item} clientId={clientId} strategyId={strategyId} onClose={onClose} />
        {canEdit ? (
          <form noValidate onSubmit={save} className="flex flex-col gap-4">
            <div className="flex flex-col gap-2">
              <Label htmlFor="item-topic">Topic</Label>
              <Input id="item-topic" value={topic} onChange={(e) => setTopic(e.target.value)} />
            </div>
            <div className="grid grid-cols-2 gap-4">
              <div className="flex flex-col gap-2">
                <Label htmlFor="item-date">Publish date</Label>
                <Input
                  id="item-date"
                  type="date"
                  min={bounds.min}
                  max={bounds.max}
                  value={date}
                  onChange={(e) => setDate(e.target.value)}
                />
              </div>
              <div className="flex flex-col gap-2">
                <Label htmlFor="item-channel">Channel</Label>
                <Select
                  id="item-channel"
                  value={channel}
                  onChange={(e) => setChannel(e.target.value as CalendarChannel)}
                >
                  {CHANNELS.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </Select>
              </div>
              <div className="flex flex-col gap-2">
                <Label htmlFor="item-status">Status</Label>
                <Select
                  id="item-status"
                  value={status}
                  onChange={(e) => setStatus(e.target.value as ItemStatus)}
                >
                  {ITEM_STATUSES.map((s) => (
                    <option key={s} value={s}>
                      {s}
                    </option>
                  ))}
                </Select>
              </div>
            </div>
            <FormError message={error} />
            <DialogFooter>
              <Button type="button" variant="outline" onClick={onClose}>
                Cancel
              </Button>
              <Button type="submit" disabled={update.isPending}>
                {update.isPending ? "Saving…" : "Save item"}
              </Button>
            </DialogFooter>
          </form>
        ) : (
          <>
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
              <dt className="text-muted-foreground">Topic</dt>
              <dd>{item.topic}</dd>
              <dt className="text-muted-foreground">Publish date</dt>
              <dd>{item.publish_date}</dd>
              <dt className="text-muted-foreground">Channel</dt>
              <dd>{item.channel}</dd>
              <dt className="text-muted-foreground">Status</dt>
              <dd>{item.status}</dd>
            </dl>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={onClose}>
                Done
              </Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

function ItemChip({
  item,
  canEdit,
  onOpen,
}: {
  item: CalendarItem;
  canEdit: boolean;
  onOpen: () => void;
}) {
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: item.id,
    disabled: !canEdit,
  });
  return (
    <button
      ref={setNodeRef}
      type="button"
      {...(canEdit ? { ...listeners, ...attributes } : {})}
      onClick={onOpen}
      className={`rounded border px-1.5 py-1 text-left text-xs hover:bg-muted ${
        canEdit ? "cursor-grab" : "cursor-pointer"
      } ${isDragging ? "opacity-40" : ""}`}
    >
      <span className="font-medium">{item.channel}</span> {item.topic}
      {item.status !== "planned" && (
        <span className="text-muted-foreground"> · {item.status}</span>
      )}
    </button>
  );
}

function DayCell({
  date,
  label,
  children,
}: {
  date: string;
  label: string;
  children: React.ReactNode;
}) {
  const { setNodeRef, isOver } = useDroppable({ id: date });
  return (
    <li
      ref={setNodeRef}
      aria-label={label}
      className={`flex min-h-24 flex-col gap-1 p-1.5 ${isOver ? "bg-muted" : "bg-background"}`}
    >
      {children}
    </li>
  );
}

// dnd-kit reads this aloud for each draggable item. Keyboard dragging is not offered: Enter or
// Space on an item opens it, and its date field moves it.
const SCREEN_READER = {
  draggable:
    "Drag with a pointer to move this item to another day, or press Enter to open it and change its date.",
};

/**
 * The month's content calendar of one strategy version. Drag an item to another day, or open
 * it and change its date (which is also the keyboard way). `canEdit` is cosmetic: the API
 * refuses members and superseded versions either way.
 */
export function StrategyCalendar({
  strategyId,
  clientId,
  month,
  canEdit,
}: {
  strategyId: string;
  clientId: string;
  month: string;
  canEdit: boolean;
}) {
  const { data, isLoading, isError } = useStrategyCalendar(strategyId);
  const update = useUpdateCalendarItem(strategyId);
  const [open, setOpen] = useState<CalendarItem | null>(null);
  const [dragging, setDragging] = useState<CalendarItem | null>(null);
  const [moveError, setMoveError] = useState<string | null>(null);
  // A small distance keeps a plain click on an item opening it instead of starting a drag.
  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 8 } }));

  if (isLoading) return <Skeleton data-testid="calendar-skeleton" className="h-40 w-full" />;
  if (isError)
    return <p className="text-sm text-muted-foreground">Couldn&apos;t load the calendar.</p>;
  const items = data ?? [];
  const day = (d: number) => `${month}-${String(d).padStart(2, "0")}`;

  async function drop({ active, over }: DragEndEvent) {
    setDragging(null);
    const item = items.find((it) => it.id === active.id);
    const target = over?.id;
    if (!item || typeof target !== "string" || target === item.publish_date) return;
    setMoveError(null);
    try {
      await update.mutateAsync({ id: item.id, patch: { publish_date: target } });
    } catch (err) {
      setMoveError(err instanceof ApiError ? err.detail : "Could not move the item. Try again.");
    }
  }

  return (
    <section aria-labelledby="calendar-heading" className="flex flex-col gap-4">
      <h3 id="calendar-heading" className={LABEL}>
        Calendar
      </h3>
      {items.length === 0 ? (
        <p className="border-y py-6 text-sm text-muted-foreground">
          This version has no calendar. Versions made before the calendar was added don&apos;t;
          regenerate the month to get one.
        </p>
      ) : (
        <>
          {canEdit && (
            <p className="text-sm text-muted-foreground">
              Drag an item to another day, or open it to change its date.
            </p>
          )}
          {moveError && (
            <p role="alert" className="text-sm text-destructive">
              {moveError}
            </p>
          )}
          <DndContext
            sensors={sensors}
            accessibility={{ screenReaderInstructions: SCREEN_READER }}
            onDragStart={({ active }) =>
              setDragging(items.find((it) => it.id === active.id) ?? null)
            }
            onDragEnd={drop}
            onDragCancel={() => setDragging(null)}
          >
            <div className="overflow-x-auto">
              <div className="min-w-[42rem]">
                <div
                  aria-hidden
                  className="grid grid-cols-7 gap-px pb-1 text-xs text-muted-foreground"
                >
                  {WEEKDAYS.map((w) => (
                    <span key={w}>{w}</span>
                  ))}
                </div>
                <ol className="grid grid-cols-7 gap-px bg-border">
                  {monthWeeks(month)
                    .flat()
                    .map((d, i) => {
                      if (d === null)
                        return <li key={`blank-${i}`} aria-hidden className="bg-muted/30" />;
                      const here = items.filter((it) => it.publish_date === day(d));
                      const count = `${here.length} ${here.length === 1 ? "item" : "items"}`;
                      return (
                        <DayCell key={d} date={day(d)} label={`${dayName(month, d)}, ${count}`}>
                          <span className="text-xs text-muted-foreground">{d}</span>
                          {here.map((it) => (
                            <ItemChip
                              key={it.id}
                              item={it}
                              canEdit={canEdit}
                              onOpen={() => setOpen(it)}
                            />
                          ))}
                        </DayCell>
                      );
                    })}
                </ol>
              </div>
            </div>
            {/* Drawn above the page, so the scrolling grid cannot clip the item being dragged. */}
            <DragOverlay>
              {dragging && (
                <div className="rounded border bg-background px-1.5 py-1 text-xs shadow-md">
                  <span className="font-medium">{dragging.channel}</span> {dragging.topic}
                </div>
              )}
            </DragOverlay>
          </DndContext>
        </>
      )}
      {open && (
        <ItemDialog
          key={open.id}
          item={open}
          month={month}
          clientId={clientId}
          strategyId={strategyId}
          canEdit={canEdit}
          onClose={() => setOpen(null)}
        />
      )}
    </section>
  );
}
