import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrategyCalendar } from "@/components/strategy/strategy-calendar";
import { ApiError } from "@/lib/api/problem";

const item = (over = {}) => ({
  id: "i1",
  strategy_id: "s1",
  position: 0,
  publish_date: "2026-12-03",
  channel: "email",
  format: "newsletter",
  topic: "Launch week",
  target_keyword: "coffee",
  call_to_action: "Subscribe",
  funnel_stage: "awareness",
  status: "planned",
  ...over,
});

let state: { data?: unknown[]; isLoading: boolean; isError: boolean };
const update = vi.fn();
const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
const generate = vi.fn();
const cancel = vi.fn();
const generateArgs: unknown[][] = [];
let pending = false;
let progress: { progress: number; message: string | null } | null = null;
vi.mock("@/lib/queries/content", async (orig) => ({
  ...(await orig<typeof import("@/lib/queries/content")>()),
  useGenerateContent: (...args: unknown[]) => {
    generateArgs.push(args);
    return {
      mutateAsync: (...a: unknown[]) => generate(...a),
      isPending: pending,
      progress,
      cancel: () => cancel(),
    };
  },
}));
vi.mock("@/lib/queries/strategy-items", async (orig) => ({
  ...(await orig<typeof import("@/lib/queries/strategy-items")>()),
  useStrategyCalendar: () => state,
  useUpdateCalendarItem: () => ({
    mutateAsync: (...a: unknown[]) => update(...a),
    isPending: false,
  }),
}));

beforeEach(() => {
  state = {
    data: [
      item(),
      item({ id: "i2", publish_date: "2026-12-03", channel: "blog", topic: "Cold brew", status: "drafted" }),
      item({ id: "i3", publish_date: "2026-12-20", channel: "linkedin", topic: "Case study" }),
    ],
    isLoading: false,
    isError: false,
  };
  update.mockReset();
  [push, generate, cancel].forEach((m) => m.mockReset());
  generateArgs.length = 0;
  pending = false;
  progress = null;
});

const view = (canEdit = true) =>
  render(<StrategyCalendar strategyId="s1" clientId="c1" month="2026-12" canEdit={canEdit} />);

describe("calendar grid", () => {
  it("puts each item on its day, labelled with the date and how many items it has", () => {
    view();
    const third = within(screen.getByRole("listitem", { name: "December 3, 2 items" }));
    expect(third.getByRole("button", { name: /email Launch week/ })).toBeInTheDocument();
    expect(third.getByRole("button", { name: /blog Cold brew/ })).toBeInTheDocument();
    const twentieth = within(screen.getByRole("listitem", { name: "December 20, 1 item" }));
    expect(twentieth.getByRole("button", { name: /linkedin Case study/ })).toBeInTheDocument();
    expect(screen.getByRole("listitem", { name: "December 4, 0 items" })).toBeInTheDocument();
  });

  it("marks an item that is no longer just planned", () => {
    view();
    expect(screen.getByRole("button", { name: /blog Cold brew/ })).toHaveTextContent(
      "blog Cold brew · drafted",
    );
    expect(screen.getByRole("button", { name: "email Launch week" })).toHaveTextContent(
      /^email Launch week$/, // planned is the default and is not repeated
    );
  });

  it("shows loading, error and empty states", () => {
    state = { isLoading: true, isError: false };
    const { rerender } = view();
    expect(screen.getByTestId("calendar-skeleton")).toBeInTheDocument();
    state = { isLoading: false, isError: true };
    rerender(<StrategyCalendar strategyId="s1" clientId="c1" month="2026-12" canEdit />);
    expect(screen.getByText(/couldn.t load the calendar/i)).toBeInTheDocument();
    state = { data: [], isLoading: false, isError: false };
    rerender(<StrategyCalendar strategyId="s1" clientId="c1" month="2026-12" canEdit />);
    expect(screen.getByText(/this version has no calendar/i)).toBeInTheDocument();
  });
});

describe("moving and editing an item", () => {
  const open = () => userEvent.click(screen.getByRole("button", { name: "email Launch week" }));

  it("moves an item with the date field, sending only the date", async () => {
    update.mockResolvedValue({});
    view();
    await open();
    const date = screen.getByLabelText("Publish date");
    expect(date).toHaveAttribute("min", "2026-12-01");
    expect(date).toHaveAttribute("max", "2026-12-31");
    await userEvent.clear(date);
    await userEvent.type(date, "2026-12-10");
    await userEvent.click(screen.getByRole("button", { name: "Save item" }));
    expect(update).toHaveBeenCalledWith({ id: "i1", patch: { publish_date: "2026-12-10" } });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("changes channel, topic and status together", async () => {
    update.mockResolvedValue({});
    view();
    await open();
    await userEvent.selectOptions(screen.getByLabelText("Channel"), "facebook");
    await userEvent.selectOptions(screen.getByLabelText("Status"), "published");
    const topic = screen.getByLabelText("Topic");
    await userEvent.clear(topic);
    await userEvent.type(topic, " Spring offer ");
    await userEvent.click(screen.getByRole("button", { name: "Save item" }));
    expect(update).toHaveBeenCalledWith({
      id: "i1",
      patch: { channel: "facebook", status: "published", topic: "Spring offer" },
    });
  });

  it("closes without a request when nothing changed", async () => {
    view();
    await open();
    await userEvent.click(screen.getByRole("button", { name: "Save item" }));
    expect(update).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("shows the server's reason and stays open when the edit is refused", async () => {
    update.mockRejectedValue(new ApiError(422, "Unprocessable", "The date must be inside 2026-12."));
    view();
    await open();
    await userEvent.selectOptions(screen.getByLabelText("Status"), "drafted");
    await userEvent.click(screen.getByRole("button", { name: "Save item" }));
    expect(await screen.findByText("The date must be inside 2026-12.")).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("shows the details read-only when editing is not allowed", async () => {
    view(false);
    await userEvent.click(screen.getByRole("button", { name: "email Launch week" }));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByText("Calendar item")).toBeInTheDocument();
    expect(dialog.getByText(/newsletter for awareness · keyword coffee/)).toBeInTheDocument();
    expect(dialog.getByText("Subscribe")).toBeInTheDocument();
    expect(dialog.queryByRole("button", { name: "Save item" })).not.toBeInTheDocument();
    expect(dialog.queryByLabelText("Publish date")).not.toBeInTheDocument();
    await userEvent.click(dialog.getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

describe("writing an item as content", () => {
  const open = (name: RegExp | string) => userEvent.click(screen.getByRole("button", { name }));

  it("offers to write a blog item as a blog post", async () => {
    view();
    await open(/blog Cold brew/);
    expect(screen.getByRole("button", { name: "Write this blog post" })).toBeInTheDocument();
  });

  it("names the platform for a social item", async () => {
    view();
    await open(/linkedin Case study/);
    expect(screen.getByRole("button", { name: "Write this LinkedIn post" })).toBeInTheDocument();
  });

  it("says email items cannot be written yet, and offers no button", async () => {
    view();
    await open("email Launch week");
    expect(screen.getByText("Email items can't be written here yet.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Write this/ })).not.toBeInTheDocument();
  });

  it("is open to people who cannot edit the calendar, since everyone can write content", async () => {
    view(false);
    await open(/linkedin Case study/);
    expect(screen.getByRole("button", { name: "Write this LinkedIn post" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save item" })).not.toBeInTheDocument();
  });

  it("writes from the item alone, tells the strategy so its item is marked drafted, and offers the draft", async () => {
    generate.mockResolvedValue({ id: "ct9" });
    view();
    await open(/linkedin Case study/);
    await userEvent.click(screen.getByRole("button", { name: "Write this LinkedIn post" }));
    expect(generate).toHaveBeenCalledWith({ calendar_item_id: "i3" });
    expect(generateArgs.at(-1)).toEqual(["c1", "s1"]);
    expect(await screen.findByText(/draft ready/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Open the draft" }));
    expect(push).toHaveBeenCalledWith("/clients/c1?tab=content&piece=ct9");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("shows the progress while writing, and lets the writer stop it", async () => {
    pending = true;
    progress = { progress: 40, message: "Outline written" };
    cancel.mockResolvedValue(null);
    view();
    await open(/blog Cold brew/);
    const status = within(screen.getByRole("dialog")).getByRole("status");
    expect(status).toHaveTextContent("Outline written (40%)");
    expect(screen.getByRole("button", { name: "Writing…" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Stop writing" }));
    expect(cancel).toHaveBeenCalledTimes(1);
    expect(await screen.findByRole("button", { name: "Stopping…" })).toBeDisabled();
  });

  it("shows why it failed, with a way to fix a missing model", async () => {
    generate.mockRejectedValue(
      new ApiError(409, "Conflict", "Set up a model for the content task in AI models."),
    );
    view();
    await open(/linkedin Case study/);
    await userEvent.click(screen.getByRole("button", { name: "Write this LinkedIn post" }));
    expect(await screen.findByText(/set up a model for the content task/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open AI models" })).toHaveAttribute("href", "/settings/ai");
    expect(screen.queryByRole("button", { name: "Open the draft" })).not.toBeInTheDocument();
  });
});
