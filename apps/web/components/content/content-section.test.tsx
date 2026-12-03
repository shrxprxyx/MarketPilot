import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ContentSection } from "@/components/content/content-section";
import { ApiError } from "@/lib/api/problem";

const piece = (over = {}) => ({
  id: "ct1",
  client_id: "c1",
  calendar_item_id: null,
  strategy_id: null,
  type: "social",
  platform: "linkedin",
  title: "Launch post",
  status: "draft",
  target_keyword: "coffee",
  seo_score: null,
  voice_score: null,
  created_by: "u1",
  created_at: "2026-12-01T10:00:00Z",
  ...over,
});

let list: Record<string, unknown>;
const filtersSeen: unknown[] = [];
const fetchNextPage = vi.fn();
const generate = vi.fn();
const cancel = vi.fn();
let pending = false;
let progress: { progress: number; message: string | null } | null = null;
vi.mock("@/lib/queries/content", async (orig) => ({
  ...(await orig<typeof import("@/lib/queries/content")>()),
  useContentList: (_clientId: string, filters: unknown) => {
    filtersSeen.push(filters);
    return list;
  },
  useGenerateContent: () => ({
    mutateAsync: (...a: unknown[]) => generate(...a),
    isPending: pending,
    progress,
    cancel: () => cancel(),
  }),
}));
vi.mock("@/components/content/content-detail", async (orig) => ({
  ...(await orig<typeof import("@/components/content/content-detail")>()),
  ContentDetailView: ({ contentId, onBack }: { contentId: string; onBack: () => void }) => (
    <div>
      detail-panel {contentId}
      <button onClick={onBack}>back</button>
    </div>
  ),
}));
let search = "";
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(search) }));
const toastSuccess = vi.fn();
vi.mock("sonner", () => ({ toast: { success: (...a: unknown[]) => toastSuccess(...a), error: vi.fn() } }));

const loaded = (items: unknown[], over = {}) => ({
  data: { pages: [{ items, next_cursor: null }] },
  isLoading: false,
  isError: false,
  hasNextPage: false,
  isFetchingNextPage: false,
  fetchNextPage,
  ...over,
});

beforeEach(() => {
  list = loaded([piece()]);
  search = "";
  filtersSeen.length = 0;
  [fetchNextPage, generate, cancel, toastSuccess].forEach((m) => m.mockReset());
  pending = false;
  progress = null;
});

const view = () => render(<ContentSection clientId="c1" />);
const fill = async (topic = "Launch day", keyword = "coffee") => {
  await userEvent.type(screen.getByLabelText("Topic"), topic);
  await userEvent.type(screen.getByLabelText("Target keyword"), keyword);
};
const submit = () => userEvent.click(screen.getByRole("button", { name: "Write it" }));

describe("writing content", () => {
  it("starts as a social post for LinkedIn, and a blog post has no platform", async () => {
    view();
    expect(screen.getByLabelText("Type")).toHaveValue("social");
    expect(screen.getByLabelText("Platform")).toHaveValue("linkedin");
    await userEvent.selectOptions(screen.getByLabelText("Type"), "blog");
    expect(screen.queryByLabelText("Platform")).not.toBeInTheDocument();
  });

  it("asks for a topic and a keyword before sending anything", async () => {
    view();
    await submit();
    expect(await screen.findByText("Say what it is about")).toBeInTheDocument();
    expect(screen.getByText("Add a target keyword")).toBeInTheDocument();
    expect(generate).not.toHaveBeenCalled();
  });

  it("sends a social post with its platform, and notes only when there are some", async () => {
    generate.mockResolvedValue({});
    view();
    await userEvent.selectOptions(screen.getByLabelText("Platform"), "x");
    await fill();
    await submit();
    await waitFor(() => expect(generate).toHaveBeenCalledTimes(1));
    expect(generate).toHaveBeenLastCalledWith({
      type: "social", platform: "x", topic: "Launch day", target_keyword: "coffee",
    });
    await userEvent.type(screen.getByLabelText("Topic"), "Second");
    await userEvent.type(screen.getByLabelText("Target keyword"), "beans");
    await userEvent.type(screen.getByLabelText("Notes (optional)"), "  Mention the discount  ");
    await submit();
    await waitFor(() => expect(generate).toHaveBeenCalledTimes(2));
    expect(generate).toHaveBeenLastCalledWith({
      type: "social", platform: "x", topic: "Second", target_keyword: "beans",
      notes: "Mention the discount",
    });
  });

  it("sends a blog post without a platform", async () => {
    generate.mockResolvedValue({});
    view();
    await userEvent.selectOptions(screen.getByLabelText("Type"), "blog");
    await fill("Cold brew at home", "cold brew");
    await submit();
    await waitFor(() => expect(generate).toHaveBeenCalledTimes(1));
    expect(generate).toHaveBeenCalledWith({
      type: "blog", topic: "Cold brew at home", target_keyword: "cold brew",
    });
  });

  it("clears the topic and keyword after a draft is ready, and says so", async () => {
    generate.mockResolvedValue({});
    view();
    await fill();
    await submit();
    await waitFor(() => expect(toastSuccess).toHaveBeenCalledWith("Draft ready"));
    expect(screen.getByLabelText("Topic")).toHaveValue("");
    expect(screen.getByLabelText("Target keyword")).toHaveValue("");
  });

  it("shows the job's progress while writing, and lets the writer cancel", async () => {
    pending = true;
    progress = { progress: 40, message: "Outline written" };
    cancel.mockResolvedValue(null);
    view();
    expect(screen.getByRole("status")).toHaveTextContent("Outline written (40%)");
    expect(screen.getByRole("button", { name: "Writing…" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(cancel).toHaveBeenCalledTimes(1);
    expect(await screen.findByRole("button", { name: "Cancelling…" })).toBeDisabled();
  });

  it("offers Cancel only while it is writing", () => {
    view();
    expect(screen.queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument();
  });

  it("explains what to expect before the first progress arrives", () => {
    pending = true;
    view();
    expect(screen.getByRole("status")).toHaveTextContent(/a blog post can take up to a minute/i);
  });

  it("shows why it failed, with a way to fix a missing model", async () => {
    generate.mockRejectedValue(
      new ApiError(409, "Conflict", "Set up a model for the content task in AI models."),
    );
    view();
    await fill();
    await submit();
    expect(await screen.findByText(/set up a model for the content task/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open AI models" })).toHaveAttribute("href", "/settings/ai");
    expect(screen.getByLabelText("Topic")).toHaveValue("Launch day"); // nothing is lost
  });

  it("shows an unexpected failure as a plain sentence without a link", async () => {
    generate.mockRejectedValue(new Error("boom"));
    view();
    await fill();
    await submit();
    expect(await screen.findByText("Something went wrong. Please try again.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Open AI models" })).not.toBeInTheDocument();
  });
});

describe("the list", () => {
  it("shows each piece with its kind, status, keyword and date", () => {
    list = loaded([
      piece(),
      piece({ id: "ct2", type: "blog", platform: null, title: "Cold brew", status: "approved" }),
    ]);
    view();
    const [first, second] = screen.getAllByRole("listitem");
    expect(within(first).getByText("Launch post")).toBeInTheDocument();
    expect(within(first).getByText("LinkedIn post")).toBeInTheDocument();
    expect(within(first).getByText("Draft")).toBeInTheDocument();
    expect(within(first).getByText("keyword: coffee")).toBeInTheDocument();
    expect(within(second).getByText("Blog post")).toBeInTheDocument();
    expect(within(second).getByText("Approved")).toBeInTheDocument();
  });

  it("shows scores only when a piece has them", () => {
    list = loaded([piece({ seo_score: 82, voice_score: 74 }), piece({ id: "ct2" })]);
    view();
    const [scored, plain] = screen.getAllByRole("listitem");
    expect(within(scored).getByText("SEO 82")).toBeInTheDocument();
    expect(within(scored).getByText("Voice 74")).toBeInTheDocument();
    expect(within(plain).queryByText(/SEO|Voice/)).not.toBeInTheDocument();
  });

  it("passes the chosen filters to the query", async () => {
    view();
    await userEvent.selectOptions(screen.getByLabelText("Filter by status"), "review");
    await userEvent.selectOptions(screen.getByLabelText("Filter by type"), "blog");
    expect(filtersSeen.at(-1)).toEqual({ status: "review", type: "blog" });
  });

  it("says so when there is no content, and when the filters match nothing", async () => {
    list = loaded([]);
    view();
    expect(screen.getByText("No content yet")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Filter by status"), "approved");
    expect(screen.getByText("Nothing matches those filters")).toBeInTheDocument();
  });

  it("shows loading and error states", () => {
    list = { isLoading: true, isError: false };
    const { rerender } = view();
    expect(screen.getByTestId("content-skeleton")).toBeInTheDocument();
    list = { isLoading: false, isError: true };
    rerender(<ContentSection clientId="c1" />);
    expect(screen.getByText(/couldn.t load the content/i)).toBeInTheDocument();
  });

  it("opens a piece when its title is clicked, and comes back to the list", async () => {
    list = loaded([piece(), piece({ id: "ct2", title: "Second post" })]);
    view();
    await userEvent.click(screen.getByRole("button", { name: "Second post" }));
    expect(screen.getByText("detail-panel ct2")).toBeInTheDocument();
    expect(screen.queryByLabelText("Topic")).not.toBeInTheDocument(); // the list gives way to it
    await userEvent.click(screen.getByRole("button", { name: "back" }));
    expect(screen.getByLabelText("Topic")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Launch post" })).toBeInTheDocument();
  });

  it("opens the piece named in the address, such as a draft just written from the calendar", () => {
    search = "tab=content&piece=ct5";
    view();
    expect(screen.getByText("detail-panel ct5")).toBeInTheDocument();
    expect(screen.queryByLabelText("Topic")).not.toBeInTheDocument();
  });

  it("loads more when there is another page", async () => {
    list = loaded([piece()], { hasNextPage: true });
    view();
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(fetchNextPage).toHaveBeenCalledTimes(1);
  });
});
