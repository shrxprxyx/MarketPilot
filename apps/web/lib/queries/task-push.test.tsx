import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import {
  useAsanaProjects,
  usePushCards,
  useTrelloBoards,
  useTrelloLists,
  type CardResult,
} from "@/lib/queries/task-push";

const calls: { path: string; init?: RequestInit }[] = [];
let answer: unknown = [];
let finished: { status: string; error?: string | null; result_ref?: unknown } = {
  status: "succeeded",
};
vi.mock("@/lib/api/client", () => ({
  apiFetch: async (path: string, init?: RequestInit) => {
    calls.push({ path, init });
    return answer;
  },
}));
vi.mock("@/lib/api/job-wait", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/job-wait")>()),
  waitForJob: async () => finished,
}));

const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
const wrapper = ({ children }: { children: React.ReactNode }) => (
  <QueryClientProvider client={qc}>{children}</QueryClientProvider>
);
const result = (id: string, status: CardResult["status"]): CardResult => ({
  task_id: id,
  status,
  external_url: status === "failed" ? null : `https://trello.com/c/${id}`,
  error: status === "failed" ? "Trello refused." : null,
});

beforeEach(() => {
  calls.length = 0;
  qc.clear();
  answer = [];
  finished = { status: "succeeded" };
});

describe("the pickers", () => {
  it("lists Trello boards, then the lists of the board that was chosen", async () => {
    answer = [{ id: "b1", name: "Launch" }];
    const boards = renderHook(() => useTrelloBoards(true), { wrapper });
    await waitFor(() => expect(boards.result.current.data).toEqual(answer));
    expect(calls[0].path).toBe("/integrations/trello/boards");

    const lists = renderHook(({ id }) => useTrelloLists(id), {
      wrapper,
      initialProps: { id: null as string | null },
    });
    expect(calls).toHaveLength(1); // no board chosen, so nothing was asked
    lists.rerender({ id: "b1" });
    await waitFor(() => expect(lists.result.current.isSuccess).toBe(true));
    expect(calls[1].path).toBe("/integrations/trello/boards/b1/lists");
  });

  it("lists Asana projects, and asks for nothing while disabled", async () => {
    const off = renderHook(() => useAsanaProjects(false), { wrapper });
    expect(off.result.current.fetchStatus).toBe("idle");
    expect(calls).toHaveLength(0);
    answer = [{ id: "9", name: "Acme / Launch" }];
    const on = renderHook(() => useAsanaProjects(true), { wrapper });
    await waitFor(() => expect(on.result.current.data).toEqual(answer));
    expect(calls[0].path).toBe("/integrations/asana/projects");
  });
});

describe("usePushCards", () => {
  it("sends the cards and resolves with each card's result when the request waited", async () => {
    answer = { job_id: null, results: [result("t1", "pushed"), result("t2", "failed")] };
    const { result: hook } = renderHook(() => usePushCards(), { wrapper });
    let out: CardResult[] = [];
    await act(async () => {
      out = await hook.current.mutateAsync({ provider: "trello", target: "l1", taskIds: ["t1", "t2"] });
    });
    expect(calls[0].path).toBe("/tasks/push");
    expect(JSON.parse(calls[0].init!.body as string)).toEqual({
      provider: "trello",
      target: "l1",
      task_ids: ["t1", "t2"],
    });
    expect(out.map((r) => r.status)).toEqual(["pushed", "failed"]); // a failed card is a result
  });

  it("follows a job when the batch was long and returns its results", async () => {
    answer = { job_id: "j1", results: null };
    finished = { status: "succeeded", result_ref: { results: [result("t1", "pushed")] } };
    const { result: hook } = renderHook(() => usePushCards(), { wrapper });
    let out: CardResult[] = [];
    await act(async () => {
      out = await hook.current.mutateAsync({ provider: "asana", target: "9", taskIds: ["t1"] });
    });
    expect(out).toEqual([result("t1", "pushed")]);
  });

  it("turns a cancelled or failed job into an error with the reason", async () => {
    answer = { job_id: "j1", results: null };
    const { result: hook } = renderHook(() => usePushCards(), { wrapper });
    finished = { status: "cancelled" };
    await act(async () => {
      await expect(
        hook.current.mutateAsync({ provider: "trello", target: "l1", taskIds: ["t1"] }),
      ).rejects.toMatchObject({ status: 499 });
    });
    finished = { status: "failed", error: "No luck." };
    await act(async () => {
      await expect(
        hook.current.mutateAsync({ provider: "trello", target: "l1", taskIds: ["t1"] }),
      ).rejects.toMatchObject({ status: 502, detail: "No luck." });
    });
  });

  it("refreshes the board afterwards so the sent cards show their link", async () => {
    answer = { job_id: null, results: [result("t1", "pushed")] };
    qc.setQueryData(["board", {}], { items: [], more: false });
    const { result: hook } = renderHook(() => usePushCards(), { wrapper });
    await act(async () => {
      await hook.current.mutateAsync({ provider: "trello", target: "l1", taskIds: ["t1"] });
    });
    expect(qc.getQueryState(["board", {}])?.isInvalidated).toBe(true);
  });
});
