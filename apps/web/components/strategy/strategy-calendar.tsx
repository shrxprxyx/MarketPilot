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
import { monthBounds, monthWeeks } from "@/lib/month";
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

function ItemDialog({
  item,
  month,
  strategyId,
  canEdit,
  onClose,
}: {
  item: CalendarItem;
  month: string;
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

/**
 * The month's content calendar of one strategy version. Every item opens a dialog; with
 * `canEdit` it can be moved with a date field (which is also the keyboard way to move it).
 * `canEdit` is cosmetic: the API refuses members and superseded versions either way.
 */
export function StrategyCalendar({
  strategyId,
  month,
  canEdit,
}: {
  strategyId: string;
  month: string;
  canEdit: boolean;
}) {
  const { data, isLoading, isError } = useStrategyCalendar(strategyId);
  const [open, setOpen] = useState<CalendarItem | null>(null);

  if (isLoading) return <Skeleton data-testid="calendar-skeleton" className="h-40 w-full" />;
  if (isError)
    return <p className="text-sm text-muted-foreground">Couldn&apos;t load the calendar.</p>;
  const items = data ?? [];
  const day = (d: number) => `${month}-${String(d).padStart(2, "0")}`;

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
        <div className="overflow-x-auto">
          <div className="min-w-[42rem]">
            <div aria-hidden className="grid grid-cols-7 gap-px pb-1 text-xs text-muted-foreground">
              {WEEKDAYS.map((w) => (
                <span key={w}>{w}</span>
              ))}
            </div>
            <ol className="grid grid-cols-7 gap-px bg-border">
              {monthWeeks(month)
                .flat()
                .map((d, i) => {
                  if (d === null) return <li key={`blank-${i}`} aria-hidden className="bg-muted/30" />;
                  const here = items.filter((it) => it.publish_date === day(d));
                  return (
                    <li
                      key={d}
                      aria-label={`${dayName(month, d)}, ${here.length} ${here.length === 1 ? "item" : "items"}`}
                      className="flex min-h-24 flex-col gap-1 bg-background p-1.5"
                    >
                      <span className="text-xs text-muted-foreground">{d}</span>
                      {here.map((it) => (
                        <button
                          key={it.id}
                          type="button"
                          onClick={() => setOpen(it)}
                          className="cursor-pointer rounded border px-1.5 py-1 text-left text-xs hover:bg-muted"
                        >
                          <span className="font-medium">{it.channel}</span> {it.topic}
                          {it.status !== "planned" && (
                            <span className="text-muted-foreground"> · {it.status}</span>
                          )}
                        </button>
                      ))}
                    </li>
                  );
                })}
            </ol>
          </div>
        </div>
      )}
      {open && (
        <ItemDialog
          key={open.id}
          item={open}
          month={month}
          strategyId={strategyId}
          canEdit={canEdit}
          onClose={() => setOpen(null)}
        />
      )}
    </section>
  );
}
