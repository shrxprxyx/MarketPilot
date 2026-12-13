import { cn } from "@/lib/utils";
import type { LiveStatus, PresenceUser } from "@/lib/realtime/socket";

const STATUS_TEXT: Record<LiveStatus, string> = {
  connecting: "Connecting",
  live: "Live",
  reconnecting: "Reconnecting",
  off: "Live updates are off",
};

/** Who else is on the board, and whether it is following changes as they happen. */
export function Presence({
  status,
  users,
  selfName,
}: {
  status: LiveStatus;
  users: PresenceUser[];
  selfName?: string;
}) {
  const others = users.filter((u) => u.name !== selfName);
  return (
    <div className="flex items-center gap-3 text-sm text-muted-foreground">
      <span aria-live="polite" className="flex items-center gap-1.5">
        <span
          aria-hidden
          className={cn(
            "size-2 rounded-full",
            status === "live" ? "bg-emerald-500" : "bg-muted-foreground/50",
          )}
        />
        {STATUS_TEXT[status]}
      </span>
      {others.length > 0 && (
        <ul aria-label="Also on the board" className="flex items-center -space-x-1.5">
          {others.map((u) => (
            <li
              key={u.user_id}
              title={u.name}
              className="flex size-7 items-center justify-center rounded-full border bg-background text-xs font-medium uppercase"
            >
              <span aria-hidden>{u.name.slice(0, 2)}</span>
              <span className="sr-only">{u.name}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
