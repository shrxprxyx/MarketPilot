import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import {
  useStrategyCalendar,
  useStrategyTasks,
  useUpdateCalendarItem,
  useUpdateTask,
} from "@/lib/queries/strategy-items";

const calls: { path: string; init?: RequestInit }[] = [];
let patchFails = false;
vi.mock("@/lib/api/client", () => ({
  apiFetch: async (path: string, init?: RequestInit) => {
    calls.push({ path, init });
    if (init?.method === "PATCH" && patchFails) throw new Error("refused");
    return init?.method === "PATCH" ? { id: "t1" } : { items: [{ id: "t1", title: "A" }] };
  },
}));

function wrapper({ children }: { children: React.ReactNode }) {
  return <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  calls.length = 0;
  patchFails = false;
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

  it("lists a version's calendar", async () => {
    const { result } = renderHook(() => useStrategyCalendar("s1"), { wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(calls[0].path).toBe("/strategies/s1/calendar");
  });

  it("patches a calendar item and refetches the calendar", async () => {
    const { result } = renderHook(
      () => ({ list: useStrategyCalendar("s1"), update: useUpdateCalendarItem("s1") }),
      { wrapper },
    );
    await waitFor(() => expect(result.current.list.isSuccess).toBe(true));
    await act(async () => {
      await result.current.update.mutateAsync({ id: "i1", patch: { publish_date: "2026-12-10" } });
    });
    const patch = calls.find((c) => c.init?.method === "PATCH");
    expect(patch?.path).toBe("/calendar-items/i1");
    expect(JSON.parse(String(patch?.init?.body))).toEqual({ publish_date: "2026-12-10" });
    await waitFor(
      () => expect(calls.filter((c) => c.path === "/strategies/s1/calendar")).toHaveLength(2),
    );
  });

  describe("moving a calendar item", () => {
    const seeded = () => {
      const qc = new QueryClient();
      const items = [
        { id: "i1", publish_date: "2026-12-03", topic: "A" },
        { id: "i2", publish_date: "2026-12-05", topic: "B" },
      ];
      qc.setQueryData(["strategy-calendar", "s1"], items);
      const wrap = ({ children }: { children: React.ReactNode }) => (
        <QueryClientProvider client={qc}>{children}</QueryClientProvider>
      );
      return { qc, wrap, items };
    };
    const dates = (qc: QueryClient) =>
      (qc.getQueryData(["strategy-calendar", "s1"]) as { publish_date: string }[]).map(
        (i) => i.publish_date,
      );

    it("shows the new date at once, before the server has answered", async () => {
      const { qc, wrap } = seeded();
      const { result } = renderHook(() => useUpdateCalendarItem("s1"), { wrapper: wrap });
      act(() => {
        result.current.mutate({ id: "i1", patch: { publish_date: "2026-12-10" } });
      });
      await waitFor(() => expect(dates(qc)[0]).toBe("2026-12-10"));
      expect(dates(qc)[1]).toBe("2026-12-05"); // the other item is untouched
    });

    it("puts the date back when the server refuses", async () => {
      patchFails = true;
      const { qc, wrap } = seeded();
      const { result } = renderHook(() => useUpdateCalendarItem("s1"), { wrapper: wrap });
      await act(async () => {
        await result.current
          .mutateAsync({ id: "i1", patch: { publish_date: "2026-12-10" } })
          .catch(() => {});
      });
      await waitFor(() => expect(result.current.isError).toBe(true));
      expect(dates(qc)[0]).toBe("2026-12-03");
    });
  });
});
