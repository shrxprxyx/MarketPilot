import { QueryClient, QueryClientProvider, QueryObserver } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import type { BoardData, BoardTask } from "@/lib/queries/tasks";
import { BOARD_MUTATION } from "@/lib/queries/tasks";
import { FALLBACK_REFETCH_MS, useLiveBoard } from "@/lib/realtime/use-live-board";
import type { BoardEvent, LiveStatus } from "@/lib/realtime/socket";

type Handlers = {
  onEvent: (e: BoardEvent) => void;
  onStatus: (s: LiveStatus) => void;
  onResync: () => void;
};
let handlers: Handlers;
const setViewing = vi.fn();
const stop = vi.fn();
vi.mock("@/lib/realtime/socket", () => ({
  watchBoard: (h: Handlers) => {
    handlers = h;
    return { stop, setViewing };
  },
}));

const card = (over: Partial<BoardTask>): BoardTask =>
  ({ id: "a", client_id: "c1", status: "todo", priority: "p3", assignee_id: null, position: 1,
     version: 1, links: [], ...over }) as BoardTask;

let qc: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={qc}>{children}</QueryClientProvider>
);
const seed = (filters: object, ...items: BoardTask[]) =>
  qc.setQueryData<BoardData>(["board", filters], { items, more: false });
const items = (filters: object) => qc.getQueryData<BoardData>(["board", filters])?.items;

beforeEach(() => {
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  setViewing.mockClear();
  stop.mockClear();
});

it("applies another window's change to every cached view that it fits", () => {
  seed({}, card({}));
  seed({ client_id: "c2" });
  seed({ client_id: "c1" }, card({}));
  renderHook(() => useLiveBoard("board"), { wrapper });
  act(() => handlers.onEvent({ type: "task.updated", task: card({ status: "doing", version: 2 }) }));
  expect(items({})?.[0].status).toBe("doing");
  expect(items({ client_id: "c1" })?.[0].status).toBe("doing");
  expect(items({ client_id: "c2" })).toEqual([]);
  act(() => handlers.onEvent({ type: "task.deleted", id: "a" }));
  expect(items({})).toEqual([]);
});

it("leaves the assignee list alone", () => {
  qc.setQueryData(["board", "assignees"], [{ user_id: "u" }]);
  renderHook(() => useLiveBoard("board"), { wrapper });
  act(() => handlers.onEvent({ type: "task.deleted", id: "a" }));
  expect(qc.getQueryData(["board", "assignees"])).toEqual([{ user_id: "u" }]);
});

it("does not talk over the user's own move that is still being saved", () => {
  seed({}, card({}));
  renderHook(() => useLiveBoard("board"), { wrapper });
  const saving = qc.getMutationCache().build(qc, {
    mutationKey: BOARD_MUTATION,
    mutationFn: () => new Promise(() => {}),
  });
  void saving.execute(undefined);
  act(() => handlers.onEvent({ type: "task.updated", task: card({ status: "done", version: 9 }) }));
  expect(items({})?.[0].status).toBe("todo");
});

it("starts a read that is already under way again, so it cannot bring back an older card", () => {
  const read = vi.fn(() => new Promise<BoardData>(() => {}));
  const watching = new QueryObserver(qc, { queryKey: ["board", {}], queryFn: read }).subscribe(() => {});
  seed({}, card({}));
  renderHook(() => useLiveBoard("board"), { wrapper });
  const before = read.mock.calls.length;
  act(() => handlers.onEvent({ type: "task.updated", task: card({ status: "done", version: 2 }) }));
  expect(items({})?.[0].status).toBe("done");
  expect(read.mock.calls.length).toBe(before + 1);
  watching();
});

it("reports presence and status, and tells the socket where the page is", () => {
  const { result, rerender } = renderHook(({ v }) => useLiveBoard(v), {
    wrapper,
    initialProps: { v: "board" },
  });
  act(() => {
    handlers.onStatus("live");
    handlers.onEvent({ type: "presence", users: [{ user_id: "u", name: "ann", viewing: "board" }] });
  });
  expect(result.current).toEqual({
    status: "live",
    users: [{ user_id: "u", name: "ann", viewing: "board" }],
  });
  rerender({ v: "c1" });
  expect(setViewing).toHaveBeenLastCalledWith("c1");
});

it("refreshes a card's comments when someone comments, and the board after a reconnect", () => {
  const spy = vi.spyOn(qc, "invalidateQueries");
  renderHook(() => useLiveBoard("board"), { wrapper });
  act(() => handlers.onEvent({ type: "comment.created", task_id: "a", count: 2 }));
  expect(spy).toHaveBeenLastCalledWith({ queryKey: ["comments", "a"] });
  act(() => handlers.onResync());
  expect(spy).toHaveBeenLastCalledWith({ queryKey: ["board"] });
});

it("falls back to reading the board every 30 seconds while live updates are off", () => {
  vi.useFakeTimers();
  const spy = vi.spyOn(qc, "invalidateQueries");
  const { unmount } = renderHook(() => useLiveBoard("board"), { wrapper });
  act(() => handlers.onStatus("off"));
  spy.mockClear();
  act(() => void vi.advanceTimersByTime(FALLBACK_REFETCH_MS * 2));
  expect(spy).toHaveBeenCalledTimes(2);
  act(() => handlers.onStatus("live"));
  spy.mockClear();
  act(() => void vi.advanceTimersByTime(FALLBACK_REFETCH_MS * 2));
  expect(spy).not.toHaveBeenCalled();
  unmount();
  expect(stop).toHaveBeenCalled();
  vi.useRealTimers();
});
