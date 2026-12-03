import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { useAuditLog } from "@/lib/queries/audit-log";

const paths: string[] = [];
vi.mock("@/lib/api/client", () => ({
  apiFetch: async (path: string) => {
    paths.push(path);
    return path.includes("cursor=") ? { items: [], next_cursor: null } : { items: [], next_cursor: "c2" };
  },
}));

function wrapper({ children }: { children: React.ReactNode }) {
  return <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  paths.length = 0;
});

describe("useAuditLog", () => {
  it("sends the filters, and follows the cursor for the next page", async () => {
    const { result } = renderHook(() => useAuditLog({ action: "client.created", entity: "client" }, true), {
      wrapper,
    });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(paths[0]).toBe("/audit-log?limit=50&action=client.created&entity=client");
    await result.current.fetchNextPage();
    await waitFor(() => expect(paths).toHaveLength(2));
    expect(paths[1]).toContain("cursor=c2");
  });

  it("sends nothing when disabled", () => {
    renderHook(() => useAuditLog({ action: "", entity: "" }, false), { wrapper });
    expect(paths).toEqual([]);
  });
});
