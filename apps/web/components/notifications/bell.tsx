"use client";

import { Bell } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { watchNotifications } from "@/lib/api/notification-stream";
import { useSession } from "@/lib/auth/session-store";
import {
  useMarkAllRead,
  useMarkRead,
  useNotifications,
  useUnreadCount,
  type AppNotification,
} from "@/lib/queries/notifications";
import { useQueryClient } from "@tanstack/react-query";

/** Where a notice leads: the card it is about, on the board. */
const href = (n: AppNotification) => (n.task_id ? `/board?card=${n.task_id}` : "/board");

/**
 * The bell in the header: an unread badge and the newest notices. New ones arrive over the
 * notification stream; if the stream is down the count is polled instead. A new notice is also
 * announced to screen readers through a polite live region.
 */
export function NotificationBell() {
  const signedIn = useSession((s) => !!s.me);
  const qc = useQueryClient();
  const [live, setLive] = useState(false);
  const [open, setOpen] = useState(false);
  const [announcement, setAnnouncement] = useState("");
  const count = useUnreadCount(live);
  const list = useNotifications(open);
  const markRead = useMarkRead();
  const markAll = useMarkAllRead();

  useEffect(() => {
    if (!signedIn) return;
    return watchNotifications({
      onLive: setLive,
      onNotice: (notice) => {
        setAnnouncement(notice.body);
        void qc.invalidateQueries({ queryKey: ["notifications"] });
      },
    });
  }, [signedIn, qc]);

  if (!signedIn) return null;
  const unread = count.data ?? 0;
  const badge = unread > 99 ? "99+" : String(unread);

  return (
    <>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger
          render={<Button variant="ghost" size="icon" className="relative" />}
          aria-label={unread ? `Notifications, ${unread} unread` : "Notifications"}
        >
          <Bell aria-hidden />
          {unread > 0 && (
            <span
              aria-hidden
              className="absolute -right-0.5 -top-0.5 grid min-w-4 place-items-center rounded-full bg-primary px-1 text-[10px] font-semibold leading-4 text-primary-foreground"
            >
              {badge}
            </span>
          )}
        </PopoverTrigger>
        <PopoverContent aria-label="Notifications">
          <div className="flex items-center justify-between border-b px-4 py-3">
            <h2 className="text-sm font-medium">Notifications</h2>
            <Button
              variant="ghost"
              size="sm"
              disabled={unread === 0 || markAll.isPending}
              onClick={() => markAll.mutate()}
            >
              Mark all read
            </Button>
          </div>
          {list.isPending ? (
            <p role="status" className="px-4 py-6 text-sm text-muted-foreground">
              Loading…
            </p>
          ) : list.isError ? (
            <p role="alert" className="px-4 py-6 text-sm text-destructive">
              Could not load your notifications.
            </p>
          ) : list.data.length === 0 ? (
            <p className="px-4 py-6 text-sm text-muted-foreground">Nothing new.</p>
          ) : (
            <ul className="max-h-96 overflow-auto">
              {list.data.map((n) => (
                <li key={n.id} className="border-b last:border-b-0">
                  <Link
                    href={href(n)}
                    onClick={() => {
                      if (!n.read_at) markRead.mutate(n.id);
                      setOpen(false);
                    }}
                    className="flex gap-3 px-4 py-3 text-sm hover:bg-muted focus-visible:bg-muted focus-visible:outline-none"
                  >
                    <span
                      aria-hidden
                      className={`mt-1.5 size-2 shrink-0 rounded-full ${n.read_at ? "bg-transparent" : "bg-primary"}`}
                    />
                    <span className="min-w-0">
                      {!n.read_at && <span className="sr-only">Unread. </span>}
                      <span className="block break-words">{n.body}</span>
                      <time dateTime={n.created_at} className="text-xs text-muted-foreground">
                        {new Date(n.created_at).toLocaleString()}
                      </time>
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </PopoverContent>
      </Popover>
      <div role="status" aria-live="polite" className="sr-only">
        {announcement}
      </div>
    </>
  );
}
