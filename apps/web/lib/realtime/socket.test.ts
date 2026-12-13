import { watchBoard } from "@/lib/realtime/socket";

let tickets = 0;
let ticketFails = false;
vi.mock("@/lib/api/client", () => ({
  apiFetch: async () => {
    if (ticketFails) throw new Error("down");
    tickets += 1;
    return { ticket: `tk${tickets}` };
  },
}));

class FakeSocket {
  static OPEN = 1;
  static all: FakeSocket[] = [];
  readyState = 1;
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  sent: string[] = [];
  closed = false;
  constructor(public url: string) {
    FakeSocket.all.push(this);
  }
  send(data: string) {
    this.sent.push(data);
  }
  close() {
    this.closed = true;
  }
}

const flush = () => vi.advanceTimersByTimeAsync(0);
const handlers = () => ({ onEvent: vi.fn(), onStatus: vi.fn(), onResync: vi.fn() });

beforeEach(() => {
  vi.useFakeTimers();
  tickets = 0;
  ticketFails = false;
  FakeSocket.all = [];
  vi.stubGlobal("WebSocket", FakeSocket);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("connects with a ticket, reports live and passes events on, ignoring junk", async () => {
  const h = handlers();
  const { stop } = watchBoard(h);
  await flush();
  const ws = FakeSocket.all[0];
  expect(ws.url).toMatch(/\/api\/v1\/ws\/tasks\?ticket=tk1$/);
  ws.onopen?.();
  expect(h.onStatus).toHaveBeenLastCalledWith("live");
  expect(h.onResync).not.toHaveBeenCalled(); // the first connection has nothing to catch up on
  ws.onmessage?.({ data: JSON.stringify({ type: "task.deleted", id: "a" }) });
  ws.onmessage?.({ data: "not json" });
  expect(h.onEvent).toHaveBeenCalledTimes(1);
  stop();
  expect(ws.closed).toBe(true);
});

it("answers the server's ping", async () => {
  const { stop } = watchBoard(handlers());
  await flush();
  const ws = FakeSocket.all[0];
  ws.onopen?.();
  ws.onmessage?.({ data: '{"type":"ping"}' });
  expect(ws.sent).toEqual(['{"type":"pong"}']);
  stop();
});

it("reconnects with a new ticket after a drop, and reads the board once more", async () => {
  const h = handlers();
  const { stop } = watchBoard(h);
  await flush();
  FakeSocket.all[0].onopen?.();
  FakeSocket.all[0].onclose?.();
  expect(h.onStatus).toHaveBeenLastCalledWith("reconnecting");
  await vi.advanceTimersByTimeAsync(1100);
  const second = FakeSocket.all[1];
  expect(second.url).toMatch(/ticket=tk2$/);
  second.onopen?.();
  expect(h.onStatus).toHaveBeenLastCalledWith("live");
  expect(h.onResync).toHaveBeenCalledTimes(1);
  stop();
});

it("says live updates are off when the socket never gets through, and keeps trying", async () => {
  const h = handlers();
  const { stop } = watchBoard(h);
  for (let i = 0; i < 3; i++) {
    await vi.advanceTimersByTimeAsync(31_000);
    FakeSocket.all.at(-1)?.onclose?.();
  }
  expect(h.onStatus).toHaveBeenLastCalledWith("off");
  const before = FakeSocket.all.length;
  await vi.advanceTimersByTimeAsync(31_000);
  expect(FakeSocket.all.length).toBeGreaterThan(before);
  stop();
});

it("retries when the ticket cannot be had", async () => {
  ticketFails = true;
  const h = handlers();
  const { stop } = watchBoard(h);
  await flush();
  expect(h.onStatus).toHaveBeenLastCalledWith("reconnecting");
  ticketFails = false;
  await vi.advanceTimersByTimeAsync(31_000);
  expect(FakeSocket.all.length).toBe(1);
  stop();
});

it("tells the server which client the window is on, and again after a reconnect", async () => {
  const { stop, setViewing } = watchBoard(handlers());
  await flush();
  const ws = FakeSocket.all[0];
  ws.onopen?.();
  setViewing("c1");
  expect(ws.sent).toEqual([JSON.stringify({ type: "presence.set", viewing: "c1" })]);
  ws.onclose?.();
  await vi.advanceTimersByTimeAsync(1100);
  const next = FakeSocket.all[1];
  next.onopen?.();
  expect(next.sent).toEqual([JSON.stringify({ type: "presence.set", viewing: "c1" })]);
  stop();
});
