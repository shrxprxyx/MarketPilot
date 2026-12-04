import { watchNotifications } from "@/lib/api/notification-stream";

let tickets = 0;
let ticketFails = false;
vi.mock("@/lib/api/client", () => ({
  apiFetch: async () => {
    if (ticketFails) throw new Error("down");
    tickets += 1;
    return { ticket: `tk${tickets}` };
  },
}));

class FakeSource {
  static all: FakeSource[] = [];
  listeners = new Map<string, (m: MessageEvent<string>) => void>();
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  closed = false;
  constructor(public url: string) {
    FakeSource.all.push(this);
  }
  addEventListener(type: string, fn: (m: MessageEvent<string>) => void) {
    this.listeners.set(type, fn);
  }
  close() {
    this.closed = true;
  }
  send(data: string) {
    this.listeners.get("notification")?.({ data } as MessageEvent<string>);
  }
}

const flush = () => vi.advanceTimersByTimeAsync(0);

beforeEach(() => {
  vi.useFakeTimers();
  tickets = 0;
  ticketFails = false;
  FakeSource.all = [];
  vi.stubGlobal("EventSource", FakeSource);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("connects with a ticket, reports live, and passes each notice on", async () => {
  const onNotice = vi.fn();
  const onLive = vi.fn();
  const stop = watchNotifications({ onNotice, onLive });
  await flush();
  const source = FakeSource.all[0];
  expect(source.url).toBe("/api/notifications/stream?ticket=tk1");
  source.onopen?.();
  expect(onLive).toHaveBeenLastCalledWith(true);
  source.send(JSON.stringify({ id: "n1" }));
  source.send("not json");
  expect(onNotice).toHaveBeenCalledTimes(1);
  expect(onNotice).toHaveBeenCalledWith({ id: "n1" });
  stop();
  expect(source.closed).toBe(true);
});

it("reconnects with a new ticket after a drop, backing off, and never gives up", async () => {
  const onLive = vi.fn();
  watchNotifications({ onNotice: vi.fn(), onLive });
  await flush();
  for (const wait of [1000, 2000, 4000, 8000, 16000, 30000, 30000]) {
    FakeSource.all.at(-1)?.onerror?.();
    expect(onLive).toHaveBeenLastCalledWith(false);
    await vi.advanceTimersByTimeAsync(wait - 1);
    const before = FakeSource.all.length;
    await vi.advanceTimersByTimeAsync(1);
    expect(FakeSource.all.length).toBe(before + 1);
  }
  expect(FakeSource.all.at(-1)?.url).toContain("ticket=tk8");
});

it("starts the backoff over once a connection works", async () => {
  watchNotifications({ onNotice: vi.fn(), onLive: vi.fn() });
  await flush();
  FakeSource.all[0].onerror?.();
  await vi.advanceTimersByTimeAsync(1000);
  FakeSource.all[1].onopen?.();
  FakeSource.all[1].onerror?.();
  const before = FakeSource.all.length;
  await vi.advanceTimersByTimeAsync(1000);
  expect(FakeSource.all.length).toBe(before + 1);
});

it("retries when a ticket cannot be had, and stops for good when told to", async () => {
  ticketFails = true;
  const onLive = vi.fn();
  const stop = watchNotifications({ onNotice: vi.fn(), onLive });
  await flush();
  expect(FakeSource.all).toHaveLength(0);
  expect(onLive).toHaveBeenCalledWith(false);
  ticketFails = false;
  await vi.advanceTimersByTimeAsync(1000);
  expect(FakeSource.all).toHaveLength(1);
  stop();
  FakeSource.all[0].onerror?.();
  await vi.advanceTimersByTimeAsync(60_000);
  expect(FakeSource.all).toHaveLength(1);
});

it("does nothing where EventSource does not exist", () => {
  vi.unstubAllGlobals();
  vi.stubGlobal("EventSource", undefined);
  expect(() => watchNotifications({ onNotice: vi.fn(), onLive: vi.fn() })()).not.toThrow();
});
