import { apiFetch } from "@/lib/api/client";
import type { BoardTask } from "@/lib/queries/tasks";

export type PresenceUser = { user_id: string; name: string; viewing: string };

export type BoardEvent =
  | { type: "task.created" | "task.updated"; task: BoardTask }
  | { type: "task.deleted"; id: string }
  | { type: "comment.created"; task_id: string; count: number }
  | { type: "presence"; users: PresenceUser[] };

/** live: delivering. reconnecting: dropped, trying again. off: never got through (a blocked socket). */
export type LiveStatus = "connecting" | "live" | "reconnecting" | "off";

type Handlers = {
  onEvent: (event: BoardEvent) => void;
  onStatus: (status: LiveStatus) => void;
  /** After a reconnect: events may have been missed, so the board reads itself once more. */
  onResync: () => void;
};

const FIRST_RETRY_MS = 1000;
const MAX_RETRY_MS = 30_000;
const OFF_AFTER_FAILURES = 3;

/**
 * Where the page opens the socket. Browsers cannot send a header on a WebSocket and the web
 * app's proxy cannot carry one, so the page connects straight to the API with a ticket.
 */
function socketUrl(ticket: string): string {
  const base =
    process.env.NEXT_PUBLIC_WS_URL ??
    `${location.protocol === "https:" ? "wss" : "ws"}://${location.hostname}:8000/api/v1/ws/tasks`;
  return `${base}?ticket=${encodeURIComponent(ticket)}`;
}

/**
 * Follows the board over a WebSocket. Every connection needs a fresh single-use ticket, so this
 * reconnects itself with exponential backoff and jitter and never gives up. Returns `stop` and
 * `setViewing` (which client's page this window is on, or "board").
 */
export function watchBoard({ onEvent, onStatus, onResync }: Handlers) {
  if (typeof WebSocket === "undefined") {
    onStatus("off");
    return { stop: () => {}, setViewing: () => {} };
  }

  let socket: WebSocket | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let failures = 0;
  let everOpened = false;
  let stopped = false;
  let viewing = "board";

  function sendViewing() {
    if (socket?.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ type: "presence.set", viewing }));
    }
  }

  function retry() {
    socket = null;
    if (stopped) return;
    failures += 1;
    onStatus(!everOpened && failures >= OFF_AFTER_FAILURES ? "off" : "reconnecting");
    const wait = Math.min(FIRST_RETRY_MS * 2 ** (failures - 1), MAX_RETRY_MS);
    timer = setTimeout(connect, wait * (0.5 + Math.random() / 2));
  }

  async function connect() {
    let ticket: string;
    try {
      ({ ticket } = await apiFetch<{ ticket: string }>("/auth/stream-ticket", { method: "POST" }));
    } catch {
      retry();
      return;
    }
    if (stopped) return;
    const ws = new WebSocket(socketUrl(ticket));
    socket = ws;
    ws.onopen = () => {
      if (failures > 0 || everOpened) onResync();
      failures = 0;
      everOpened = true;
      onStatus("live");
      if (viewing !== "board") sendViewing();
    };
    ws.onmessage = (message) => {
      try {
        const event = JSON.parse(message.data as string) as BoardEvent | { type: "ping" };
        if (event.type === "ping") ws.send(JSON.stringify({ type: "pong" }));
        else onEvent(event);
      } catch {
        // a garbled frame is ignored; the board is always read from the API
      }
    };
    ws.onclose = () => {
      if (socket === ws) retry();
    };
  }

  onStatus("connecting");
  void connect();

  return {
    stop() {
      stopped = true;
      clearTimeout(timer);
      socket?.close();
      socket = null;
    },
    setViewing(next: string) {
      viewing = next;
      sendViewing();
    },
  };
}
