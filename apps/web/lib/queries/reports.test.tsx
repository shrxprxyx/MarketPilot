import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { useDeleteReport, useGenerateReport, useReports } from "@/lib/queries/reports";

const calls: { path: string; init?: RequestInit }[] = [];
let finished: { status: string; error?: string | null } = { status: "succeeded" };
vi.mock("@/lib/api/client", () => ({
  apiFetch: async (path: string, init?: RequestInit) => {
    calls.push({ path, init });
    if (init?.method === "POST") return { job_id: "j1", report_id: "r1" };
    if (init?.method === "DELETE") return undefined;
    return { items: [{ id: "r1" }], next_cursor: null };
  },
}));
vi.mock("@/lib/api/job-wait", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/job-wait")>()),
  waitForJob: async () => finished,
}));

const wrapper = ({ children }: { children: React.ReactNode }) => (
  <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>
);
beforeEach(() => {
  calls.length = 0;
  finished = { status: "succeeded" };
});

describe("report queries", () => {
  it("lists a client's reports a page at a time", async () => {
    const { result } = renderHook(() => useReports("c1"), { wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(calls[0].path).toBe("/clients/c1/reports?limit=20");
    expect(result.current.data?.pages[0].items[0].id).toBe("r1");
  });

  it("starts a report with an Idempotency-Key and resolves with its id when it is built", async () => {
    const { result } = renderHook(() => useGenerateReport("c1"), { wrapper });
    let id = "";
    await act(async () => {
      id = await result.current.mutateAsync({ month: "2026-03", sections: ["audit"] });
    });
    const post = calls.find((c) => c.init?.method === "POST")!;
    expect(post.path).toBe("/clients/c1/reports");
    expect((post.init!.headers as Record<string, string>)["Idempotency-Key"]).toMatch(/\S{8,}/);
    expect(JSON.parse(post.init!.body as string)).toEqual({ month: "2026-03", sections: ["audit"] });
    expect(id).toBe("r1");
  });

  it("turns a cancelled or failed job into an error with the reason", async () => {
    const { result } = renderHook(() => useGenerateReport("c1"), { wrapper });
    finished = { status: "cancelled" };
    await act(async () => {
      await expect(
        result.current.mutateAsync({ month: "2026-03", sections: ["audit"] }),
      ).rejects.toMatchObject({ status: 499 });
    });
    finished = { status: "failed", error: "No luck." };
    await act(async () => {
      await expect(
        result.current.mutateAsync({ month: "2026-03", sections: ["audit"] }),
      ).rejects.toMatchObject({ status: 502, detail: "No luck." });
    });
  });

  it("deletes a report by id", async () => {
    const { result } = renderHook(() => useDeleteReport("c1"), { wrapper });
    await act(async () => {
      await result.current.mutateAsync("r1");
    });
    expect(calls.at(-1)).toMatchObject({ path: "/reports/r1", init: { method: "DELETE" } });
  });
});
