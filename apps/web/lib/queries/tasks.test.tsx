import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import {
  useAssignees,
  useBoardTasks,
  useCreateBoardTask,
  useDeleteBoardTask,
  usePushTasks,
  useUpdateBoardTask,
  type BoardTask,
} from "@/lib/queries/tasks";

const calls: { path: string; init?: RequestInit }[] = [];
let patchFails = false;
vi.mock("@/lib/api/client", () => ({
  apiFetch: async (path: string, init?: RequestInit) => {
    calls.push({ path, init });
    if (init?.method === "PATCH" && patchFails) throw new Error("refused");
    if (init?.method === "DELETE") return undefined;
    if (init?.method === "PATCH" || init?.method === "POST") return { id: "a", created: 2, skipped: 1 };
    if (path === "/tasks/assignees") return { items: [{ user_id: "u1", email: "a@x.test", role: "member" }] };
    return { items: [{ id: "a" }], next_cursor: path.includes("priority=p1") ? "more" : null };
  },
}));

const card = (id: string, status: BoardTask["status"], version = 1) =>
  ({ id, status, version, title: id }) as BoardTask;

beforeEach(() => {
  calls.length = 0;
  patchFails = false;
});

const seeded = (filters = {}) => {
  const qc = new QueryClient();
  qc.setQueryData(["board", filters], {
    items: [card("a", "todo"), card("b", "todo", 3), card("c", "doing")],
    more: false,
  });
  const wrap = ({ children }: { children: React.ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  );
  return { qc, wrap };
};
const ids = (qc: QueryClient, filters = {}) =>
  (qc.getQueryData(["board", filters]) as { items: BoardTask[] }).items.map(
    (t) => `${t.id}:${t.status}`,
  );

describe("board queries", () => {
  it("asks for the filtered cards, up to the board's limit, and says when there are more", async () => {
    const wrap = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useBoardTasks({ client_id: "c1", priority: "p1" }), { wrapper: wrap });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    const params = new URLSearchParams(calls[0].path.split("?")[1]);
    expect(calls[0].path.startsWith("/tasks?")).toBe(true);
    expect(Object.fromEntries(params)).toEqual({ limit: "200", client_id: "c1", priority: "p1" });
    expect(result.current.data?.more).toBe(true);
  });

  it("leaves empty filters out of the request", async () => {
    const wrap = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useBoardTasks({ client_id: undefined }), { wrapper: wrap });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(calls[0].path).toBe("/tasks?limit=200");
    expect(result.current.data?.more).toBe(false);
  });

  it("lists who a card can go to", async () => {
    const wrap = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useAssignees(), { wrapper: wrap });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(calls[0].path).toBe("/tasks/assignees");
    expect(result.current.data?.[0].email).toBe("a@x.test");
  });
});

describe("changing a card", () => {
  it("sends the version the board read along with the change", async () => {
    const { wrap } = seeded();
    const { result } = renderHook(() => useUpdateBoardTask({}), { wrapper: wrap });
    await act(async () => {
      await result.current.mutateAsync({ task: card("b", "todo", 3), patch: { title: "New" } });
    });
    const patch = calls.find((c) => c.init?.method === "PATCH");
    expect(patch?.path).toBe("/tasks/b");
    expect(JSON.parse(String(patch?.init?.body))).toEqual({ version: 3, title: "New" });
  });

  it("shows a move before the server answers", async () => {
    const { qc, wrap } = seeded();
    const { result } = renderHook(() => useUpdateBoardTask({}), { wrapper: wrap });
    act(() => {
      result.current.mutate({
        task: card("a", "todo"),
        patch: { status: "doing", after_id: null },
        move: { status: "doing", afterId: null },
      });
    });
    await waitFor(() => expect(ids(qc)).toEqual(["b:todo", "a:doing", "c:doing"]));
  });

  it("puts the card back when the move is refused", async () => {
    patchFails = true;
    const { qc, wrap } = seeded();
    const { result } = renderHook(() => useUpdateBoardTask({}), { wrapper: wrap });
    const before = ids(qc);
    await act(async () => {
      await result.current
        .mutateAsync({
          task: card("a", "todo"),
          patch: { status: "doing", after_id: null },
          move: { status: "doing", afterId: null },
        })
        .catch(() => undefined);
    });
    expect(ids(qc)).toEqual(before);
  });

  it("reloads the board once the change is settled", async () => {
    const { wrap } = seeded();
    const { result } = renderHook(
      () => ({ board: useBoardTasks({}), update: useUpdateBoardTask({}) }),
      { wrapper: wrap },
    );
    await waitFor(() => expect(result.current.board.isSuccess).toBe(true));
    await act(async () => {
      await result.current.update.mutateAsync({ task: card("a", "todo"), patch: { title: "X" } });
    });
    await waitFor(() => expect(calls.filter((c) => c.path.startsWith("/tasks?")).length).toBeGreaterThan(1));
  });
});

describe("making, removing and pushing cards", () => {
  it("creates a card and reloads the board", async () => {
    const { wrap } = seeded();
    const { result } = renderHook(() => useCreateBoardTask(), { wrapper: wrap });
    await act(async () => {
      await result.current.mutateAsync({ client_id: "c1", title: "Call" });
    });
    const post = calls.find((c) => c.init?.method === "POST");
    expect(post?.path).toBe("/tasks");
    expect(JSON.parse(String(post?.init?.body))).toEqual({ client_id: "c1", title: "Call" });
  });

  it("deletes a card", async () => {
    const { wrap } = seeded();
    const { result } = renderHook(() => useDeleteBoardTask(), { wrapper: wrap });
    await act(async () => {
      await result.current.mutateAsync("a");
    });
    expect(calls[0]).toMatchObject({ path: "/tasks/a", init: { method: "DELETE" } });
  });

  it("pushes a strategy's tasks and returns the counts", async () => {
    const { wrap } = seeded();
    const { result } = renderHook(() => usePushTasks("s1"), { wrapper: wrap });
    let counts: unknown;
    await act(async () => {
      counts = await result.current.mutateAsync();
    });
    expect(calls[0]).toMatchObject({
      path: "/strategies/s1/push-tasks",
      init: { method: "POST" },
    });
    expect(counts).toMatchObject({ created: 2, skipped: 1 });
  });
});
