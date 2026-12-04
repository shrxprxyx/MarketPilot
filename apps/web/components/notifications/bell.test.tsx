import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NotificationBell } from "@/components/notifications/bell";
import { useSession } from "@/lib/auth/session-store";
import type { AppNotification } from "@/lib/queries/notifications";

let handlers: { onNotice: (n: AppNotification) => void; onLive: (b: boolean) => void } | undefined;
const stop = vi.fn();
vi.mock("@/lib/api/notification-stream", () => ({
  watchNotifications: (h: typeof handlers) => {
    handlers = h;
    return stop;
  },
}));

let count = 0;
let items: AppNotification[] = [];
let listState: "ok" | "loading" | "error" = "ok";
const markRead = vi.fn();
const markAll = vi.fn();
const countArgs: boolean[] = [];
vi.mock("@/lib/queries/notifications", async (orig) => ({
  ...(await orig<typeof import("@/lib/queries/notifications")>()),
  useUnreadCount: (live: boolean) => {
    countArgs.push(live);
    return { data: count };
  },
  useNotifications: () => ({
    isPending: listState === "loading",
    isError: listState === "error",
    data: items,
  }),
  useMarkRead: () => ({ mutate: markRead, isPending: false }),
  useMarkAllRead: () => ({ mutate: markAll, isPending: false }),
}));

const notice = (id: string, over: Partial<AppNotification> = {}): AppNotification => ({
  id,
  type: "task_assigned",
  body: `Notice ${id}`,
  task_id: `t-${id}`,
  read_at: null,
  created_at: "2026-12-01T10:00:00Z",
  ...over,
});

const view = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <NotificationBell />
    </QueryClientProvider>,
  );

beforeEach(() => {
  count = 0;
  items = [];
  listState = "ok";
  handlers = undefined;
  countArgs.length = 0;
  markRead.mockReset();
  markAll.mockReset();
  stop.mockReset();
  useSession.setState({
    me: { user_id: "u", tenant_id: "t", role: "member", email: "a@b.co", tenant_name: "A" },
  } as never);
});

it("shows nothing and opens no stream when signed out", () => {
  useSession.setState({ me: null } as never);
  const { container } = view();
  expect(container).toBeEmptyDOMElement();
  expect(handlers).toBeUndefined();
});

it("names the unread count for screen readers and caps the badge", () => {
  count = 3;
  view();
  expect(screen.getByRole("button", { name: "Notifications, 3 unread" })).toBeInTheDocument();
});

it("has a plain name when there is nothing unread", () => {
  view();
  expect(screen.getByRole("button", { name: "Notifications" })).toBeInTheDocument();
});

it("caps a large count at 99+", () => {
  count = 250;
  view();
  expect(screen.getByText("99+")).toBeInTheDocument();
});

it("lists notices with a link to the card, unread ones marked", async () => {
  count = 1;
  items = [notice("a"), notice("b", { read_at: "2026-12-01T11:00:00Z", task_id: null })];
  view();
  await userEvent.click(screen.getByRole("button", { name: /Notifications/ }));
  const first = screen.getByRole("link", { name: /Notice a/ });
  expect(first).toHaveAttribute("href", "/board?card=t-a");
  expect(within(first).getByText(/Unread\./)).toBeInTheDocument();
  const second = screen.getByRole("link", { name: /Notice b/ });
  expect(second).toHaveAttribute("href", "/board");
  expect(within(second).queryByText(/Unread\./)).not.toBeInTheDocument();
});

it("marks a notice read when it is followed, but not one already read", async () => {
  items = [notice("a"), notice("b", { read_at: "2026-12-01T11:00:00Z" })];
  view();
  await userEvent.click(screen.getByRole("button", { name: /Notifications/ }));
  await userEvent.click(screen.getByRole("link", { name: /Notice b/ }));
  expect(markRead).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: /Notifications/ }));
  await userEvent.click(screen.getByRole("link", { name: /Notice a/ }));
  expect(markRead).toHaveBeenCalledWith("a");
});

it("marks everything read, only when something is unread", async () => {
  count = 2;
  items = [notice("a")];
  view();
  await userEvent.click(screen.getByRole("button", { name: /Notifications/ }));
  await userEvent.click(screen.getByRole("button", { name: "Mark all read" }));
  expect(markAll).toHaveBeenCalledTimes(1);
});

it("disables mark all read when nothing is unread", async () => {
  items = [notice("a", { read_at: "2026-12-01T11:00:00Z" })];
  view();
  await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
  expect(screen.getByRole("button", { name: "Mark all read" })).toBeDisabled();
});

it("says so while the list loads", async () => {
  listState = "loading";
  view();
  await userEvent.click(screen.getByRole("button", { name: /Notifications/ }));
  expect(screen.getByText("Loading…")).toBeInTheDocument();
});

it("says so when there is nothing new", async () => {
  view();
  await userEvent.click(screen.getByRole("button", { name: /Notifications/ }));
  expect(screen.getByText("Nothing new.")).toBeInTheDocument();
});

it("says so when the list could not be loaded", async () => {
  listState = "error";
  view();
  await userEvent.click(screen.getByRole("button", { name: /Notifications/ }));
  expect(screen.getByRole("alert")).toHaveTextContent("Could not load your notifications.");
});

it("announces a notice that arrives over the stream", async () => {
  view();
  await act(async () => handlers?.onNotice(notice("z", { body: "Sam assigned you a card." })));
  expect(screen.getByText("Sam assigned you a card.")).toBeInTheDocument();
});

it("polls only while the stream is not delivering", async () => {
  view();
  expect(countArgs.at(-1)).toBe(false);
  await act(async () => handlers?.onLive(true));
  expect(countArgs.at(-1)).toBe(true);
  await act(async () => handlers?.onLive(false));
  expect(countArgs.at(-1)).toBe(false);
});

it("closes the stream when it goes away", () => {
  const { unmount } = view();
  unmount();
  expect(stop).toHaveBeenCalled();
});
