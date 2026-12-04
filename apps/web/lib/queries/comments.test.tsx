import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import {
  useComments,
  useDeleteComment,
  useEditComment,
  usePostComment,
} from "@/lib/queries/comments";

const calls: { path: string; init?: RequestInit }[] = [];
vi.mock("@/lib/api/client", () => ({
  apiFetch: async (path: string, init?: RequestInit) => {
    calls.push({ path, init });
    if (path.startsWith("/tasks/t1/comments?")) return { items: [{ id: "c1" }], next_cursor: "x" };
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

it("reads a card's thread and says when there is more", async () => {
  const { wrap } = setup();
  const { result } = renderHook(() => useComments("t1"), { wrapper: wrap });
  await waitFor(() => expect(result.current.isSuccess).toBe(true));
  expect(result.current.data).toEqual({ items: [{ id: "c1" }], more: true });
  expect(calls[0].path).toBe("/tasks/t1/comments?limit=100");
});

it("posts, edits and deletes, then reloads the thread", async () => {
  const { qc, wrap } = setup();
  const spy = vi.spyOn(qc, "invalidateQueries");
  const post = renderHook(() => usePostComment("t1"), { wrapper: wrap });
  await act(() => post.result.current.mutateAsync({ body: "hi", mentions: ["u1"] }));
  expect(calls[0].path).toBe("/tasks/t1/comments");
  expect(calls[0].init?.method).toBe("POST");
  expect(JSON.parse(String(calls[0].init?.body))).toEqual({ body: "hi", mentions: ["u1"] });

  const edit = renderHook(() => useEditComment("t1"), { wrapper: wrap });
  await act(() => edit.result.current.mutateAsync({ id: "c1", body: "yo", mentions: [] }));
  expect(calls[1].path).toBe("/task-comments/c1");
  expect(calls[1].init?.method).toBe("PATCH");
  expect(JSON.parse(String(calls[1].init?.body))).toEqual({ body: "yo", mentions: [] });

  const del = renderHook(() => useDeleteComment("t1"), { wrapper: wrap });
  await act(() => del.result.current.mutateAsync("c1"));
  expect(calls[2].init?.method).toBe("DELETE");
  expect(spy).toHaveBeenCalledTimes(3);
  expect(spy).toHaveBeenCalledWith({ queryKey: ["comments", "t1"] });
});
