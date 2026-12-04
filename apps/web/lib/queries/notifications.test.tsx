import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import {
  POLL_MS,
  useMarkAllRead,
  useMarkRead,
  useNotifications,
  useUnreadCount,
} from "@/lib/queries/notifications";

const calls: { path: string; init?: RequestInit }[] = [];
vi.mock("@/lib/api/client", () => ({
  apiFetch: async (path: string, init?: RequestInit) => {
    calls.push({ path, init });
    if (path === "/notifications/unread-count") return { count: 4 };
    if (path.startsWith("/notifications?")) return { items: [{ id: "n1" }] };
    return {};
  },
}));

const setup = () => {
  const qc = new QueryClient();
  const wrap = ({ children }: { children: React.ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  );
  return { qc, wrap };
};
beforeEach(() => {
  calls.length = 0;
});

it("reads the unread count and polls once a minute only while the stream is down", async () => {
  const { qc, wrap } = setup();
  const down = renderHook(() => useUnreadCount(false), { wrapper: wrap });
  await waitFor(() => expect(down.result.current.data).toBe(4));
  expect(qc.getQueryCache().find({ queryKey: ["notifications", "count"] })?.observers[0].options.refetchInterval).toBe(POLL_MS);
  down.unmount();
  const live = renderHook(() => useUnreadCount(true), { wrapper: wrap });
  await waitFor(() => expect(live.result.current.data).toBe(4));
  expect(qc.getQueryCache().find({ queryKey: ["notifications", "count"] })?.observers[0].options.refetchInterval).toBe(false);
});

it("reads the list only when asked", async () => {
  const { wrap } = setup();
  const idle = renderHook(() => useNotifications(false), { wrapper: wrap });
  expect(idle.result.current.fetchStatus).toBe("idle");
  const open = renderHook(() => useNotifications(true), { wrapper: wrap });
  await waitFor(() => expect(open.result.current.data).toEqual([{ id: "n1" }]));
  expect(calls.at(-1)?.path).toBe("/notifications?limit=20");
});

it("marks one or all read and refreshes the bell", async () => {
  const { qc, wrap } = setup();
  const spy = vi.spyOn(qc, "invalidateQueries");
  const one = renderHook(() => useMarkRead(), { wrapper: wrap });
  await act(() => one.result.current.mutateAsync("n1"));
  expect(calls[0]).toMatchObject({ path: "/notifications/n1/read", init: { method: "POST" } });
  const all = renderHook(() => useMarkAllRead(), { wrapper: wrap });
  await act(() => all.result.current.mutateAsync());
  expect(calls[1]).toMatchObject({ path: "/notifications/read-all", init: { method: "POST" } });
  expect(spy).toHaveBeenCalledTimes(2);
  expect(spy).toHaveBeenCalledWith({ queryKey: ["notifications"] });
});
