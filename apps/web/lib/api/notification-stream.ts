import { apiFetch } from "@/lib/api/client";
import type { AppNotification } from "@/lib/queries/notifications";

const FIRST_RETRY_MS = 1000;
const MAX_RETRY_MS = 30_000;

type Handlers = {
  onNotice: (notice: AppNotification) => void;
  /** True once the stream is delivering, false when it drops: the bell polls while it is false. */
  onLive: (live: boolean) => void;
};

/**
 * Follows the signed-in user's notifications over Server-Sent Events. Returns a function that
 * stops. As with job streams, each connection needs a fresh single-use ticket, so this
 * reconnects itself (EventSource's own retry would replay a spent ticket), backing off up to 30
 * seconds, and never gives up: the server ends a stream every 30 minutes on purpose.
 */
export function watchNotifications({ onNotice, onLive }: Handlers): () => void {
  if (typeof EventSource === "undefined") return () => {};

  let source: EventSource | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let failures = 0;
  let stopped = false;

  function stop() {
    stopped = true;
    clearTimeout(timer);
    source?.close();
    source = null;
  }

  function retry() {
    source?.close();
    source = null;
    if (stopped) return;
    onLive(false);
    const wait = Math.min(FIRST_RETRY_MS * 2 ** failures, MAX_RETRY_MS);
    failures += 1;
    timer = setTimeout(connect, wait);
  }

  async function connect() {
    let ticket: string;
    try {
      ({ ticket } = await apiFetch<{ ticket: string }>("/auth/stream-ticket", {
        method: "POST",
      }));
    } catch {
      retry();
      return;
    }
    if (stopped) return;
    source = new EventSource(`/api/notifications/stream?ticket=${encodeURIComponent(ticket)}`);
    source.onopen = () => {
      failures = 0;
      onLive(true);
    };
    source.addEventListener("notification", (message) => {
      try {
        onNotice(JSON.parse((message as MessageEvent<string>).data) as AppNotification);
      } catch {
        // a garbled frame is ignored; the list is always read from the API
      }
    });
    source.onerror = retry;
  }

  void connect();
  return stop;
}
