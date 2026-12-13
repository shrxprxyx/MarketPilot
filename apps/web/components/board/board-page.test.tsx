import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { BoardPage } from "@/components/board/board-page";
import { useSession } from "@/lib/auth/session-store";

const replace = vi.fn();
let search = "";
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  usePathname: () => "/board",
  useSearchParams: () => new URLSearchParams(search),
}));

// The board itself is tested on its own; here it only shows what the page handed it.
vi.mock("@/components/board/board", () => ({
  Board: (p: { tasks: { id: string }[]; canPlan: boolean }) => (
    <div data-testid="board" data-cards={p.tasks.length} data-can-plan={String(p.canPlan)} />
  ),
}));

let board: { data?: { items: unknown[]; more: boolean }; isLoading: boolean; isError: boolean };
const seen: unknown[] = [];
vi.mock("@/lib/queries/tasks", async (orig) => ({
  ...(await orig<typeof import("@/lib/queries/tasks")>()),
  useBoardTasks: (filters: unknown) => {
    seen.push(filters);
    return board;
  },
  useAssignees: () => ({ data: [{ user_id: "u1", email: "sam@x.test", role: "member" }] }),
  useCreateBoardTask: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useUpdateBoardTask: () => ({ mutate: vi.fn(), mutateAsync: vi.fn(), isPending: false }),
  useDeleteBoardTask: () => ({ mutateAsync: vi.fn(), isPending: false }),
}));
// The socket is tested on its own; here the page only shows what it reports.
let live: { status: string; users: { user_id: string; name: string; viewing: string }[] };
const viewing: string[] = [];
vi.mock("@/lib/realtime/use-live-board", () => ({
  useLiveBoard: (v: string) => {
    viewing.push(v);
    return live;
  },
}));
vi.mock("@/lib/queries/clients", () => ({
  useClients: () => ({
    data: { items: [{ id: "c1", name: "Acme" }, { id: "c2", name: "Beta" }] },
    isLoading: false,
  }),
}));

const signIn = (role: "admin" | "manager" | "member") =>
  useSession.setState({
    me: { user_id: "u", tenant_id: "t", role, email: "e@x.test", tenant_name: "T" },
  } as never);

beforeEach(() => {
  replace.mockReset();
  seen.length = 0;
  viewing.length = 0;
  live = { status: "live", users: [] };
  search = "";
  board = { data: { items: [{ id: "a" }], more: false }, isLoading: false, isError: false };
  signIn("manager");
});

describe("the board page", () => {
  it("shows the board to a manager with a New card button", () => {
    render(<BoardPage />);
    expect(screen.getByRole("heading", { name: "Board" })).toBeInTheDocument();
    expect(screen.getByTestId("board")).toHaveAttribute("data-cards", "1");
    expect(screen.getByTestId("board")).toHaveAttribute("data-can-plan", "true");
    expect(screen.getByRole("button", { name: "New card" })).toBeInTheDocument();
  });

  it("shows a member the board without New card", () => {
    signIn("member");
    render(<BoardPage />);
    expect(screen.getByTestId("board")).toHaveAttribute("data-can-plan", "false");
    expect(screen.queryByRole("button", { name: "New card" })).not.toBeInTheDocument();
  });

  it("opens the new card dialog", async () => {
    render(<BoardPage />);
    await userEvent.click(screen.getByRole("button", { name: "New card" }));
    expect(screen.getByRole("heading", { name: "New card" })).toBeInTheDocument();
  });

  it("reads the filters from the address", () => {
    search = "client_id=c2&priority=p1&assignee_id=u1";
    render(<BoardPage />);
    expect(seen.at(-1)).toEqual({ client_id: "c2", priority: "p1", assignee_id: "u1" });
    expect(screen.getByLabelText("Client")).toHaveValue("c2");
    expect(screen.getByLabelText("Priority")).toHaveValue("p1");
  });

  it("ignores a priority it does not know", () => {
    search = "priority=p9";
    render(<BoardPage />);
    expect(seen.at(-1)).toEqual({ client_id: undefined, assignee_id: undefined, priority: undefined });
  });

  it("writes a chosen filter into the address, keeping the others", async () => {
    search = "client_id=c1";
    render(<BoardPage />);
    await userEvent.selectOptions(screen.getByLabelText("Priority"), "p2");
    expect(replace).toHaveBeenCalledWith("/board?client_id=c1&priority=p2");
  });

  it("removes a filter from the address when cleared, and drops the query when none is left", async () => {
    search = "client_id=c1";
    render(<BoardPage />);
    await userEvent.selectOptions(screen.getByLabelText("Client"), "");
    expect(replace).toHaveBeenCalledWith("/board");
  });

  it("opens the filters in a sheet on a phone", async () => {
    render(<BoardPage />);
    await userEvent.click(screen.getByRole("button", { name: "Filters" }));
    expect(screen.getByText("Filter the board")).toBeInTheDocument();
  });

  it("marks the Filters button when a filter is on", () => {
    search = "priority=p1";
    render(<BoardPage />);
    expect(screen.getByRole("button", { name: "Filters (on)" })).toBeInTheDocument();
  });
});

describe("what the page says instead of a board", () => {
  it("shows a skeleton while loading", () => {
    board = { isLoading: true, isError: false };
    render(<BoardPage />);
    expect(screen.getByTestId("board-skeleton")).toBeInTheDocument();
    expect(screen.queryByTestId("board")).not.toBeInTheDocument();
  });

  it("says it could not load", () => {
    board = { isLoading: false, isError: true };
    render(<BoardPage />);
    expect(screen.getByText("Couldn't load the board.")).toBeInTheDocument();
  });

  it("tells a manager how to get the first cards", () => {
    board = { data: { items: [], more: false }, isLoading: false, isError: false };
    render(<BoardPage />);
    expect(screen.getByText(/push a strategy's tasks to the board/i)).toBeInTheDocument();
  });

  it("tells a member there are none, and a filtered board that nothing matches", () => {
    signIn("member");
    board = { data: { items: [], more: false }, isLoading: false, isError: false };
    const { unmount } = render(<BoardPage />);
    expect(screen.getByText("No cards yet.")).toBeInTheDocument();
    unmount();
    search = "priority=p1";
    render(<BoardPage />);
    expect(screen.getByText("No cards match these filters.")).toBeInTheDocument();
  });

  it("warns when the board shows only the first cards", () => {
    board = { data: { items: [{ id: "a" }], more: true }, isLoading: false, isError: false };
    render(<BoardPage />);
    expect(screen.getByRole("status")).toHaveTextContent("Showing the first 200 cards");
  });
});

describe("live updates", () => {
  it("says whether it is live, and lists the others on the board but not the user", () => {
    live = {
      status: "live",
      users: [
        { user_id: "u", name: "e", viewing: "board" },
        { user_id: "u2", name: "sam", viewing: "board" },
      ],
    };
    signIn("admin");
    render(<BoardPage />);
    expect(screen.getByText("Live")).toBeInTheDocument();
    const list = screen.getByRole("list", { name: "Also on the board" });
    expect(list).toHaveTextContent("sam");
    expect(list).not.toHaveTextContent(/\be\b/);
  });

  it("tells the socket which client it is looking at", () => {
    search = "client_id=c2";
    signIn("admin");
    render(<BoardPage />);
    expect(viewing.at(-1)).toBe("c2");
  });
});
