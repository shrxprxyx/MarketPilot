import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { useStrategyTasks, useUpdateTask } from "@/lib/queries/strategy-items";

const calls: { path: string; init?: RequestInit }[] = [];
vi.mock("@/lib/api/client", () => ({
  apiFetch: async (path: string, init?: RequestInit) => {
    calls.push({ path, init });
    return init?.method === "PATCH" ? { id: "t1" } : { items: [{ id: "t1", title: "A" }] };
  },
}));

function wrapper({ children }: { children: React.ReactNode }) {
  return <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  calls.length = 0;
});

describe("strategy task hooks", () => {
  it("lists a version's tasks", async () => {
    const { result } = renderHook(() => useStrategyTasks("s1"), { wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(calls[0].path).toBe("/strategies/s1/tasks");
    expect(result.current.data).toEqual([{ id: "t1", title: "A" }]);
  });

  it("patches a task with the changed fields and refetches the list", async () => {
    const { result } = renderHook(
      () => ({ list: useStrategyTasks("s1"), update: useUpdateTask("s1") }),
      { wrapper },
    );
    await waitFor(() => expect(result.current.list.isSuccess).toBe(true));
    await act(async () => {
      await result.current.update.mutateAsync({ id: "t1", patch: { priority: "p1" } });
    });
    const patch = calls.find((c) => c.init?.method === "PATCH");
    expect(patch?.path).toBe("/strategy-tasks/t1");
    expect(JSON.parse(String(patch?.init?.body))).toEqual({ priority: "p1" });
    await waitFor(() => expect(calls.filter((c) => c.path === "/strategies/s1/tasks")).toHaveLength(2));
  });
});
