import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { ApiError } from "@/lib/api/problem";
import {
  useContent,
  useContentAction,
  useContentList,
  useContentPreview,
  useGenerateContent,
  useUpdateContent,
} from "@/lib/queries/content";

const calls: { path: string; init?: RequestInit }[] = [];
let postFails = false;
vi.mock("@/lib/api/client", () => ({
  apiFetchText: async (path: string) => {
    calls.push({ path });
    return { text: "<p>preview</p>", filename: null };
  },
  apiFetch: async (path: string, init?: RequestInit) => {
    calls.push({ path, init });
    if (init?.method === "PATCH" || path.startsWith("/content/ct1/")) return { id: "ct1", status: "review" };
    if (init?.method === "POST" && postFails) throw new Error("connection lost");
    if (init?.method === "POST") return { job_id: "j1", content_id: null };
    if (init?.method === "DELETE") return {};
    if (path === "/content/ct1") return { id: "ct1", title: "A post" };
    return { items: [{ id: "ct1" }], next_cursor: path.includes("cursor=") ? null : "c2" };
  },
}));

// The stream reports progress, then the job's last state; `holdFinal` waits for a cancel.
let finish: Record<string, unknown> = {};
let holdFinal = false;
let releaseFinal: (() => void) | null = null;
const stopWatching = vi.fn();
vi.mock("@/lib/api/job-stream", () => ({
  isFinished: (status: string) => ["succeeded", "failed", "cancelled"].includes(status),
  watchJob: (_id: string, h: { onEvent: (e: unknown) => void }) => {
    queueMicrotask(() =>
      h.onEvent({ job_id: "j1", type: "content", status: "running", progress: 40, message: "Outline written", error: null, result_ref: null }),
    );
    const last = () =>
      h.onEvent({
        job_id: "j1",
        type: "content",
        status: "succeeded",
        progress: 100,
        message: "Content ready",
        error: null,
        result_ref: { content_id: "ct1" },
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

const posts = () => calls.filter((c) => c.init?.method === "POST");
const keys = () => posts().map((c) => new Headers(c.init?.headers).get("Idempotency-Key"));
const SOCIAL = { type: "social", platform: "x", topic: "Launch", target_keyword: "coffee" } as const;

describe("content list and detail", () => {
  it("lists a client's content with the filters in the query, and follows the cursor", async () => {
    const { result } = renderHook(() => useContentList("c1", { status: "draft", type: "blog" }), {
      wrapper,
    });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(calls[0].path).toBe("/clients/c1/content?limit=20&status=draft&type=blog");
    await act(async () => {
      await result.current.fetchNextPage();
    });
    expect(calls[1].path).toBe("/clients/c1/content?limit=20&cursor=c2&status=draft&type=blog");
  });

  it("leaves the filters out of the query when they are empty", async () => {
    const { result } = renderHook(() => useContentList("c1", { status: "", type: "" }), { wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(calls[0].path).toBe("/clients/c1/content?limit=20");
  });

  it("loads one piece, and asks for nothing without an id", async () => {
    const { result, rerender } = renderHook(({ id }) => useContent(id), {
      wrapper,
      initialProps: { id: null as string | null },
    });
    expect(calls).toEqual([]);
    rerender({ id: "ct1" });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(calls[0].path).toBe("/content/ct1");
  });
});

describe("useGenerateContent", () => {
  it("sends the request with an idempotency key, waits for the job and returns the piece", async () => {
    const { result } = renderHook(() => useGenerateContent("c1"), { wrapper });
    let made: unknown;
    await act(async () => {
      made = await result.current.mutateAsync(SOCIAL);
    });
    expect(made).toEqual({ id: "ct1", title: "A post" });
    expect(posts()[0].path).toBe("/clients/c1/content");
    expect(JSON.parse(String(posts()[0].init?.body))).toEqual(SOCIAL);
    expect(keys()[0]).toMatch(/^[A-Za-z0-9._:-]{8,100}$/);
    expect(stopWatching).toHaveBeenCalled();
    expect(result.current.progress).toBeNull();
  });

  it("can write from a calendar item alone", async () => {
    const { result } = renderHook(() => useGenerateContent("c1"), { wrapper });
    await act(async () => {
      await result.current.mutateAsync({ calendar_item_id: "i1" });
    });
    expect(JSON.parse(String(posts()[0].init?.body))).toEqual({ calendar_item_id: "i1" });
  });

  it("marks the calendar item drafted when written from one, by refreshing that strategy's calendar", async () => {
    const qc = new QueryClient();
    qc.setQueryData(["strategy-calendar", "s1"], [{ id: "i1", status: "planned" }]);
    const wrap = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useGenerateContent("c1", "s1"), { wrapper: wrap });
    await act(async () => {
      await result.current.mutateAsync({ calendar_item_id: "i1" });
    });
    expect(qc.getQueryState(["strategy-calendar", "s1"])?.isInvalidated).toBe(true);
  });

  it("leaves a calendar alone when the piece did not come from one", async () => {
    const qc = new QueryClient();
    qc.setQueryData(["strategy-calendar", "s1"], []);
    const wrap = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useGenerateContent("c1"), { wrapper: wrap });
    await act(async () => {
      await result.current.mutateAsync(SOCIAL);
    });
    expect(qc.getQueryState(["strategy-calendar", "s1"])?.isInvalidated).toBe(false);
  });

  it("refetches the list once the piece exists", async () => {
    const { result } = renderHook(
      () => ({ list: useContentList("c1", { status: "", type: "" }), gen: useGenerateContent("c1") }),
      { wrapper },
    );
    await waitFor(() => expect(result.current.list.isSuccess).toBe(true));
    await act(async () => {
      await result.current.gen.mutateAsync(SOCIAL);
    });
    await waitFor(
      () => expect(calls.filter((c) => c.path === "/clients/c1/content?limit=20").length).toBe(2),
    );
  });

  it("reports the job's progress while it runs", async () => {
    const seen: (number | undefined)[] = [];
    const { result } = renderHook(
      () => {
        const g = useGenerateContent("c1");
        seen.push(g.progress?.progress);
        return g;
      },
      { wrapper },
    );
    await act(async () => {
      await result.current.mutateAsync(SOCIAL);
    });
    expect(seen).toContain(40);
  });

  it("rejects with the job's error, pointing to AI models for setup problems", async () => {
    finish = { status: "failed", error: "Set up a model for the content task in AI models.", result_ref: null };
    const { result } = renderHook(() => useGenerateContent("c1"), { wrapper });
    let error: unknown;
    await act(async () => {
      error = await result.current.mutateAsync(SOCIAL).catch((e) => e);
    });
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(409);
    finish = { status: "failed", error: "The model call failed.", result_ref: null };
    await act(async () => {
      error = await result.current.mutateAsync(SOCIAL).catch((e) => e);
    });
    expect((error as ApiError).status).toBe(502);
    expect((error as ApiError).detail).toBe("The model call failed.");
  });

  it("cancels the running job with a DELETE, and says nothing was saved", async () => {
    finish = { status: "cancelled", result_ref: null, message: "Cancelled" };
    holdFinal = true;
    const { result } = renderHook(() => useGenerateContent("c1"), { wrapper });
    let run: Promise<unknown> = Promise.resolve();
    act(() => {
      run = result.current.mutateAsync(SOCIAL).catch((e) => e);
    });
    await waitFor(() => expect(result.current.progress?.progress).toBe(40));
    await act(async () => {
      await result.current.cancel();
      releaseFinal?.(); // the worker stops at its next checkpoint and the job ends cancelled
    });
    expect(calls.find((c) => c.path === "/jobs/j1")?.init?.method).toBe("DELETE");
    let error: unknown;
    await act(async () => {
      error = await run;
    });
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).detail).toMatch(/cancelled.*nothing was saved/i);
  });

  it("has nothing to cancel when no job is running", async () => {
    const { result } = renderHook(() => useGenerateContent("c1"), { wrapper });
    await act(async () => {
      await result.current.cancel();
    });
    expect(calls.some((c) => c.init?.method === "DELETE")).toBe(false);
  });

  it("reuses the key after a lost response, so a retry cannot be billed twice", async () => {
    const { result } = renderHook(() => useGenerateContent("c1"), { wrapper });
    postFails = true;
    await act(async () => {
      await result.current.mutateAsync(SOCIAL).catch(() => {});
    });
    postFails = false;
    await act(async () => {
      await result.current.mutateAsync(SOCIAL);
    });
    const [first, retry] = keys();
    expect(retry).toBe(first);
  });

  it("uses a new key after a success, and a separate one for a different request", async () => {
    const { result } = renderHook(() => useGenerateContent("c1"), { wrapper });
    postFails = true;
    await act(async () => {
      await result.current.mutateAsync({ ...SOCIAL, topic: "Other" }).catch(() => {});
    });
    postFails = false;
    for (const request of [SOCIAL, SOCIAL]) {
      await act(async () => {
        await result.current.mutateAsync(request);
      });
    }
    expect(new Set(keys()).size).toBe(3);
  });
});

describe("editing and review", () => {
  const detailKey = ["content-detail", "ct1"];
  function seeded() {
    const qc = new QueryClient();
    qc.setQueryData(detailKey, { id: "ct1", status: "draft" });
    const wrap = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    );
    return { qc, wrap };
  }

  it("patches only the fields it is given, and shows the answer at once", async () => {
    const { qc, wrap } = seeded();
    const { result } = renderHook(() => useUpdateContent("ct1", "c1"), { wrapper: wrap });
    await act(async () => {
      await result.current.mutateAsync({ title: "New" });
    });
    const patch = calls.find((c) => c.init?.method === "PATCH");
    expect(patch?.path).toBe("/content/ct1");
    expect(JSON.parse(String(patch?.init?.body))).toEqual({ title: "New" });
    expect(qc.getQueryData(detailKey)).toEqual({ id: "ct1", status: "review" });
  });

  it("posts each review step to its own endpoint, with an address only when publishing", async () => {
    const { wrap } = seeded();
    const { result } = renderHook(() => useContentAction("ct1", "c1"), { wrapper: wrap });
    for (const action of ["submit", "request-changes", "approve"] as const) {
      await act(async () => {
        await result.current.mutateAsync({ action });
      });
    }
    await act(async () => {
      await result.current.mutateAsync({ action: "publish", published_url: "https://example.com/p" });
    });
    const steps = calls.filter((c) => c.init?.method === "POST");
    expect(steps.map((c) => c.path)).toEqual([
      "/content/ct1/submit",
      "/content/ct1/request-changes",
      "/content/ct1/approve",
      "/content/ct1/publish",
    ]);
    expect(steps[0].init?.body).toBeUndefined();
    expect(JSON.parse(String(steps[3].init?.body))).toEqual({ published_url: "https://example.com/p" });
  });

  it("refreshes the list and the preview after a change", async () => {
    const { qc, wrap } = seeded();
    qc.setQueryData(["content-preview", "ct1"], "<p>old</p>");
    qc.setQueryData(["content", "c1", { status: "", type: "" }], { pages: [], pageParams: [] });
    const { result } = renderHook(() => useUpdateContent("ct1", "c1"), { wrapper: wrap });
    await act(async () => {
      await result.current.mutateAsync({ body: "x" });
    });
    expect(qc.getQueryState(["content-preview", "ct1"])?.isInvalidated).toBe(true);
    expect(qc.getQueryState(["content", "c1", { status: "", type: "" }])?.isInvalidated).toBe(true);
  });

  it("loads the sanitised page for the preview only when asked", async () => {
    const { result, rerender } = renderHook(({ on }) => useContentPreview("ct1", on), {
      wrapper,
      initialProps: { on: false },
    });
    expect(calls).toEqual([]);
    rerender({ on: true });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(calls[0].path).toBe("/content/ct1/export?format=html");
    expect(result.current.data).toBe("<p>preview</p>");
  });
});
