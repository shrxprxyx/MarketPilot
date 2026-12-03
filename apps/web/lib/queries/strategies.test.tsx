import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { ApiError } from "@/lib/api/problem";
import { useBudget } from "@/lib/queries/budget";
import { useApproveStrategy, useGenerateStrategy, useStrategies } from "@/lib/queries/strategies";

const calls: { path: string; init?: RequestInit }[] = [];
let postFails = false;
// When set, the job's last event is held back until the job is cancelled.
let holdFinal = false;
let releaseFinal: (() => void) | null = null;
vi.mock("@/lib/api/client", () => ({
  apiFetch: async (path: string, init?: RequestInit) => {
    calls.push({ path, init });
    if (init?.method === "DELETE") releaseFinal?.();
    if (init?.method === "POST" && postFails) throw new Error("connection lost");
    if (init?.method === "POST") return { job_id: "j1", strategy_id: null };
    if (path === "/strategies/s1") return { id: "s1" };
    return { items: [], next_cursor: null };
  },
}));

// The stream reports progress, then the job's last state, as the API's stream would.
let finish: Record<string, unknown> = {};
const stopWatching = vi.fn();
vi.mock("@/lib/api/job-stream", () => ({
  isFinished: (status: string) => ["succeeded", "failed", "cancelled"].includes(status),
  watchJob: (_id: string, h: { onEvent: (e: unknown) => void }) => {
    queueMicrotask(() =>
      h.onEvent({ job_id: "j1", type: "strategy", status: "running", progress: 40, message: "Plan written", error: null, result_ref: null }),
    );
    const last = () =>
        h.onEvent({
          job_id: "j1",
          type: "strategy",
          status: "succeeded",
          progress: 100,
          message: "Strategy ready",
          error: null,
          result_ref: { strategy_id: "s1" },
          ...finish,
        });
    if (holdFinal) releaseFinal = last;
    else setTimeout(last, 5);
    return stopWatching;
  },
}));

function wrapper({ children }: { children: React.ReactNode }) {
  return <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  calls.length = 0;
  postFails = false;
  finish = {};
  holdFinal = false;
  releaseFinal = null;
  stopWatching.mockClear();
});

const sentKeys = () =>
  calls
    .filter((c) => c.init?.method === "POST")
    .map((c) => new Headers(c.init?.headers).get("Idempotency-Key"));

describe("strategy hooks", () => {
  it("lists a client's strategies", async () => {
    const { result } = renderHook(() => useStrategies("c1"), { wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(calls[0].path).toBe("/clients/c1/strategies?limit=100");
  });

  it("generates with the month as JSON and refetches the list", async () => {
    const { result } = renderHook(
      () => ({ list: useStrategies("c1"), gen: useGenerateStrategy("c1") }),
      { wrapper },
    );
    await waitFor(() => expect(result.current.list.isSuccess).toBe(true));
    await act(async () => {
      await result.current.gen.mutateAsync({ month: "2026-12" });
    });
    const post = calls.find((c) => c.init?.method === "POST");
    expect(post?.path).toBe("/clients/c1/strategies");
    expect(JSON.parse(String(post?.init?.body))).toEqual({ month: "2026-12" });
    await waitFor(
      () =>
        expect(calls.filter((c) => c.path === "/clients/c1/strategies?limit=100").length).toBe(2),
    );
  });

  it("waits for the job and resolves with the strategy it made", async () => {
    const { result } = renderHook(() => useGenerateStrategy("c1"), { wrapper });
    let made: unknown;
    await act(async () => {
      made = await result.current.mutateAsync({ month: "2026-12" });
    });
    expect(made).toEqual({ id: "s1" });
    expect(calls.map((c) => c.path)).toContain("/strategies/s1");
    expect(stopWatching).toHaveBeenCalled(); // the stream is closed once the job is done
    expect(result.current.progress).toBeNull(); // nothing is shown after it finishes
  });

  it("reports the job's progress while it runs", async () => {
    const seen: (number | undefined)[] = [];
    const { result } = renderHook(
      () => {
        const g = useGenerateStrategy("c1");
        seen.push(g.progress?.progress);
        return g;
      },
      { wrapper },
    );
    await act(async () => {
      await result.current.mutateAsync({ month: "2026-12" });
    });
    expect(seen).toContain(40);
  });

  it("rejects with the job's error, pointing to AI models for setup problems", async () => {
    finish = { status: "failed", error: "Set up a model for the strategy task in AI models.", result_ref: null };
    const { result } = renderHook(() => useGenerateStrategy("c1"), { wrapper });
    let error: unknown;
    await act(async () => {
      error = await result.current.mutateAsync({ month: "2026-12" }).catch((e) => e);
    });
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(409);
    finish = { status: "failed", error: "The model call failed.", result_ref: null };
    await act(async () => {
      error = await result.current.mutateAsync({ month: "2026-12" }).catch((e) => e);
    });
    expect((error as ApiError).status).toBe(502);
    expect((error as ApiError).detail).toBe("The model call failed.");
  });

  it("refetches the budget after generating, since spend changed", async () => {
    const { result } = renderHook(
      () => ({ budget: useBudget(true), gen: useGenerateStrategy("c1") }),
      { wrapper },
    );
    await waitFor(() => expect(result.current.budget.isSuccess).toBe(true));
    await act(async () => {
      await result.current.gen.mutateAsync({ month: "2026-12" });
    });
    await waitFor(() => expect(calls.filter((c) => c.path === "/ai/budget").length).toBe(2));
  });

  it("reuses the key after a failure, so a retry cannot be billed twice", async () => {
    const { result } = renderHook(() => useGenerateStrategy("c1"), { wrapper });
    postFails = true;
    await act(async () => {
      await result.current.mutateAsync({ month: "2026-12" }).catch(() => {});
    });
    postFails = false;
    await act(async () => {
      await result.current.mutateAsync({ month: "2026-12" });
    });
    const [first, retry] = sentKeys();
    expect(first).toMatch(/^[A-Za-z0-9._:-]{8,100}$/); // the format the API accepts
    expect(retry).toBe(first);
  });

  it("uses a new key after a success, and a separate one for each month", async () => {
    const { result } = renderHook(() => useGenerateStrategy("c1"), { wrapper });
    postFails = true;
    await act(async () => {
      await result.current.mutateAsync({ month: "2026-11" }).catch(() => {});
    });
    postFails = false;
    for (const month of ["2026-12", "2026-12"]) {
      await act(async () => {
        await result.current.mutateAsync({ month });
      });
    }
    expect(new Set(sentKeys()).size).toBe(3);
  });

  it("still sends a valid key where crypto.randomUUID is unavailable", async () => {
    vi.stubGlobal("crypto", {}); // plain http on a LAN address has no randomUUID
    try {
      const { result } = renderHook(() => useGenerateStrategy("c1"), { wrapper });
      await act(async () => {
        await result.current.mutateAsync({ month: "2026-12" });
      });
      expect(sentKeys()[0]).toMatch(/^[A-Za-z0-9._:-]{8,100}$/);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("approves a version with a POST and refetches the list", async () => {
    const { result } = renderHook(
      () => ({ list: useStrategies("c1"), approve: useApproveStrategy("c1") }),
      { wrapper },
    );
    await waitFor(() => expect(result.current.list.isSuccess).toBe(true));
    await act(async () => {
      await result.current.approve.mutateAsync("s1");
    });
    const post = calls.find((c) => c.path === "/strategies/s1/approve");
    expect(post?.init?.method).toBe("POST");
    await waitFor(
      () =>
        expect(calls.filter((c) => c.path === "/clients/c1/strategies?limit=100").length).toBe(2),
    );
  });

  it("cancels the running job with a DELETE", async () => {
    finish = { status: "cancelled", result_ref: null, message: "Cancelled" };
    holdFinal = true;
    const { result } = renderHook(() => useGenerateStrategy("c1"), { wrapper });
    let run: Promise<unknown> = Promise.resolve();
    act(() => {
      run = result.current.mutateAsync({ month: "2026-12" }).catch((e) => e);
    });
    await waitFor(() => expect(result.current.progress?.progress).toBe(40));
    await act(async () => {
      await result.current.cancel();
    });
    const del = calls.find((c) => c.path === "/jobs/j1");
    expect(del?.init?.method).toBe("DELETE");
    let error: unknown;
    await act(async () => {
      error = await run;
    });
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).detail).toMatch(/cancelled/i);
  });

  it("has nothing to cancel when no job is running", async () => {
    const { result } = renderHook(() => useGenerateStrategy("c1"), { wrapper });
    await act(async () => {
      await result.current.cancel();
    });
    expect(calls.some((c) => c.init?.method === "DELETE")).toBe(false);
  });
});
