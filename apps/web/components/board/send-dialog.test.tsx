import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SendDialog } from "@/components/board/send-dialog";
import { ApiError } from "@/lib/api/problem";
import type { Integration } from "@/lib/integrations";
import type { BoardTask } from "@/lib/queries/tasks";
import type { CardResult } from "@/lib/queries/task-push";

type Picked = { data?: { id: string; name: string }[]; isLoading: boolean; isError: boolean; error?: unknown };
const push = vi.fn();
let connections: { data?: Integration[]; isLoading: boolean } = { isLoading: false };
let boards: Picked, lists: Picked, projects: Picked;
let pending = false;
let progress: { progress: number; message: string | null } | null = null;
const listsFor = vi.fn();

vi.mock("@/lib/queries/integrations", () => ({ useIntegrations: () => connections }));
vi.mock("@/lib/queries/task-push", () => ({
  useTrelloBoards: () => boards,
  useTrelloLists: (id: string | null) => {
    listsFor(id);
    return lists;
  },
  useAsanaProjects: () => projects,
  usePushCards: () => ({ mutateAsync: (...a: unknown[]) => push(...a), isPending: pending, progress }),
}));

const link = (provider: string, over: Partial<Integration> = {}): Integration => ({
  provider, status: "connected", label: "agency", last_error: null, connected_at: "2026-12-01T10:00:00Z", ...over,
});
const card = (id: string, title: string) => ({ id, title }) as BoardTask;
const result = (id: string, status: CardResult["status"], over: Partial<CardResult> = {}): CardResult => ({
  task_id: id, status, error: null, external_url: status === "failed" ? null : `https://trello.com/c/${id}`, ...over,
});

const onClose = vi.fn();
const open = (tasks = [card("t1", "Write the post")]) => render(<SendDialog tasks={tasks} onClose={onClose} />);

beforeEach(() => {
  [push, onClose, listsFor].forEach((m) => m.mockReset());
  connections = { data: [link("trello"), link("asana")], isLoading: false };
  boards = { data: [{ id: "b1", name: "Launch" }], isLoading: false, isError: false };
  lists = { data: [{ id: "l1", name: "To do" }], isLoading: false, isError: false };
  projects = { data: [{ id: "9", name: "Acme / Launch" }], isLoading: false, isError: false };
  pending = false;
  progress = null;
});

describe("choosing where", () => {
  it("starts on Trello when it is connected, and asks for a board, then a list", async () => {
    const user = userEvent.setup();
    open();
    expect(screen.getByRole("radio", { name: "Trello" })).toBeChecked();
    expect(screen.getByRole("button", { name: "Send card" })).toBeDisabled();
    expect(screen.queryByLabelText("List")).not.toBeInTheDocument(); // no board yet
    await user.selectOptions(screen.getByLabelText("Board"), "b1");
    await user.selectOptions(screen.getByLabelText("List"), "l1");
    expect(listsFor).toHaveBeenLastCalledWith("b1");
    expect(screen.getByRole("button", { name: "Send card" })).toBeEnabled();
  });

  it("switches to Asana and asks for a project, forgetting the Trello choice", async () => {
    const user = userEvent.setup();
    open();
    await user.selectOptions(screen.getByLabelText("Board"), "b1");
    await user.click(screen.getByRole("radio", { name: "Asana" }));
    expect(screen.queryByLabelText("Board")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send card" })).toBeDisabled();
    await user.selectOptions(screen.getByLabelText("Project"), "9");
    expect(screen.getByRole("button", { name: "Send card" })).toBeEnabled();
  });

  it("shows a tool that is not connected, and does not let it be chosen", () => {
    connections = { data: [link("trello"), link("asana", { status: "needs_reconnect" })], isLoading: false };
    open();
    expect(screen.getByRole("radio", { name: /Asana/ })).toBeDisabled();
    expect(screen.getByText("(not connected)")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Trello" })).toBeChecked();
  });

  it("points to Integrations when neither tool is connected", () => {
    connections = { data: [], isLoading: false };
    open();
    expect(screen.getByRole("link", { name: "Open Integrations" })).toHaveAttribute("href", "/settings/integrations");
    expect(screen.getByRole("button", { name: "Send card" })).toBeDisabled();
  });

  it("says when the boards cannot be loaded, and while they load", () => {
    boards = { isLoading: true, isError: false };
    const { unmount } = open();
    expect(screen.getByTestId("board-skeleton")).toBeInTheDocument();
    unmount();
    boards = { isLoading: false, isError: true, error: new ApiError(409, "Conflict", "Connect Trello first.") };
    open();
    expect(screen.getByText(/Couldn.t load the board \(Connect Trello first\.\)/)).toBeInTheDocument();
  });
});

describe("sending", () => {
  async function pick(user: ReturnType<typeof userEvent.setup>) {
    await user.selectOptions(screen.getByLabelText("Board"), "b1");
    await user.selectOptions(screen.getByLabelText("List"), "l1");
  }

  it("sends the cards to the chosen list and shows what happened to each", async () => {
    push.mockResolvedValue([
      result("t1", "pushed"),
      result("t2", "already"),
      result("t3", "failed", { error: "Trello refused to create the card (400)." }),
    ]);
    const user = userEvent.setup();
    open([card("t1", "Write the post"), card("t2", "Design the banner"), card("t3", "Book the shoot")]);
    expect(screen.getByRole("button", { name: "Send 3 cards" })).toBeDisabled();
    await pick(user);
    await user.click(screen.getByRole("button", { name: "Send 3 cards" }));
    expect(push).toHaveBeenCalledWith({ provider: "trello", target: "l1", taskIds: ["t1", "t2", "t3"] });
    expect(await screen.findByText("1 sent, 1 already sent before, 1 failed.")).toBeInTheDocument();
    expect(screen.getByText("Failed: Trello refused to create the card (400).")).toBeInTheDocument();
    expect(screen.getByText("Design the banner")).toBeInTheDocument();
    const open1 = screen.getAllByRole("link", { name: "Open it" });
    expect(open1[0]).toHaveAttribute("href", "https://trello.com/c/t1");
    expect(open1[0]).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("only offers a web address as a link, whatever the card's stored value", async () => {
    push.mockResolvedValue([result("t1", "pushed", { external_url: "javascript:alert(1)" })]);
    const user = userEvent.setup();
    open();
    await pick(user);
    await user.click(screen.getByRole("button", { name: "Send card" }));
    await screen.findByText("Cards sent");
    expect(screen.queryByRole("link", { name: "Open it" })).not.toBeInTheDocument();
  });

  it("sends only the failed cards again and merges the answer into the list", async () => {
    push
      .mockResolvedValueOnce([result("t1", "pushed"), result("t2", "failed", { error: "Busy." })])
      .mockResolvedValueOnce([result("t2", "pushed")]);
    const user = userEvent.setup();
    open([card("t1", "One"), card("t2", "Two")]);
    await pick(user);
    await user.click(screen.getByRole("button", { name: "Send 2 cards" }));
    await user.click(await screen.findByRole("button", { name: "Try the failed card again" }));
    expect(push).toHaveBeenLastCalledWith({ provider: "trello", target: "l1", taskIds: ["t2"] });
    expect(await screen.findByText("2 sent.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Try the failed/ })).not.toBeInTheDocument();
  });

  it("says nothing was sent when every card failed", async () => {
    push.mockResolvedValue([result("t1", "failed", { error: "Trello rejected the API key or token." })]);
    const user = userEvent.setup();
    open();
    await pick(user);
    await user.click(screen.getByRole("button", { name: "Send card" }));
    expect(await screen.findByText("Nothing was sent")).toBeInTheDocument();
  });

  it("shows the reason and stays open when the request could not be made", async () => {
    push.mockRejectedValue(new ApiError(409, "Conflict", "Connect Trello in the integration settings first."));
    const user = userEvent.setup();
    open();
    await pick(user);
    await user.click(screen.getByRole("button", { name: "Send card" }));
    expect(await screen.findByText("Connect Trello in the integration settings first.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send card" })).toBeEnabled();
  });

  it("shows the job's progress while it sends and does not allow a second click", () => {
    pending = true;
    progress = { progress: 40, message: "Sent 3 of 7" };
    open();
    expect(screen.getByText("Sent 3 of 7")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sending…" })).toBeDisabled();
  });

  it("closes from Cancel and from Done", async () => {
    push.mockResolvedValue([result("t1", "pushed")]);
    const user = userEvent.setup();
    const { unmount } = open();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onClose).toHaveBeenCalledTimes(1);
    unmount();
    open();
    await pick(user);
    await user.click(screen.getByRole("button", { name: "Send card" }));
    await user.click(await screen.findByRole("button", { name: "Done" }));
    expect(onClose).toHaveBeenCalledTimes(2);
  });
});
