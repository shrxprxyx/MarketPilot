import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ContentDetailView } from "@/components/content/content-detail";
import { ApiError } from "@/lib/api/problem";

type Role = "admin" | "manager" | "member";
let me: { user_id: string; role: Role } | null;
vi.mock("@/lib/auth/session-store", () => ({
  useSession: (sel: (s: unknown) => unknown) => sel({ me }),
}));

const piece = (over = {}) => ({
  id: "ct1",
  client_id: "c1",
  calendar_item_id: null,
  strategy_id: null,
  type: "blog",
  platform: null,
  title: "Cold brew at home",
  status: "draft",
  target_keyword: "cold brew",
  seo_score: null,
  voice_score: null,
  created_by: "author",
  created_at: "2026-12-01T10:00:00Z",
  outline: null,
  published_url: null,
  published_at: null,
  approved_by: null,
  approved_at: null,
  sources: [] as { chunk_id: string; document_title: string; excerpt: string }[],
  warnings: [] as string[],
  provider: "openai",
  model_used: "gpt-4o-mini",
  tokens_in: 2000,
  tokens_out: 1000,
  cost_usd: "0.0009" as string | null,
  variations: [
    { id: "v1", label: "A", body: "## Intro\n\nSteep it slowly.", meta: {}, is_selected: true, result_notes: null },
  ],
  ...over,
});

let query: { data?: unknown; isLoading: boolean; isError: boolean };
let preview: { data?: string; isLoading: boolean; isError: boolean };
const update = vi.fn();
const act = vi.fn();
const previewEnabled = vi.fn();
const analyse = vi.fn();
const select = vi.fn();
const create = vi.fn();
const record = vi.fn();
const wordpress = vi.fn();
vi.mock("@/lib/queries/content", async (orig) => ({
  ...(await orig<typeof import("@/lib/queries/content")>()),
  useContent: () => query,
  useUpdateContent: () => ({ mutateAsync: (...a: unknown[]) => update(...a), isPending: false }),
  useContentAction: () => ({ mutateAsync: (...a: unknown[]) => act(...a), isPending: false }),
  useSelectWinner: () => ({ mutate: (...a: unknown[]) => select(...a), isPending: false }),
  useCreateVariations: () => ({ mutate: (...a: unknown[]) => create(...a), isPending: false }),
  usePublishToWordPress: () => ({ mutateAsync: (...a: unknown[]) => wordpress(...a), isPending: false }),
  useRecordResults: () => ({ mutateAsync: (...a: unknown[]) => record(...a), isPending: false }),
  useSeoAnalysis: () => ({ mutate: (...a: unknown[]) => analyse(...a), isPending: false }),
  useContentPreview: (_id: string, enabled: boolean) => {
    previewEnabled(enabled);
    return preview;
  },
}));
const integrations: { data?: unknown[]; isLoading: boolean } = { data: [], isLoading: false };
const integrationsEnabled = vi.fn();
vi.mock("@/lib/queries/integrations", () => ({
  useIntegrations: (enabled: boolean) => {
    integrationsEnabled(enabled);
    return integrations;
  },
  useWordPressCategories: () => ({ data: [], isLoading: false, isError: false }),
}));
const download = vi.fn();
vi.mock("@/lib/api/content-export", () => ({
  downloadContent: (...a: unknown[]) => download(...a),
}));
const toastSuccess = vi.fn();
const toastError = vi.fn();
vi.mock("sonner", () => ({
  toast: { success: (...a: unknown[]) => toastSuccess(...a), error: (...a: unknown[]) => toastError(...a) },
}));

const onBack = vi.fn();
const view = () => render(<ContentDetailView contentId="ct1" onBack={onBack} />);
const as = (role: Role, user_id = "someone") => {
  me = { user_id, role };
};

beforeEach(() => {
  as("manager");
  query = { data: piece(), isLoading: false, isError: false };
  preview = { data: "<!doctype html><p>Rendered</p>", isLoading: false, isError: false };
  [update, act, analyse, select, create, record, previewEnabled, download, toastSuccess, toastError, onBack].forEach((m) => m.mockReset());
});

const meta = {
  seo: {
    score: 81,
    checks: [
      { name: "keyword_in_title", weight: 15, earned: 15, reason: "The keyword is in the title." },
      { name: "length", weight: 15, earned: 6, reason: "320 words (aim for 800 or more)." },
    ],
  },
  voice: {
    score: 70,
    rules: {
      banned_found: [{ term: "cheap", context: "a cheap cup" }],
      required_found: [],
      required_missing: ["small batch"],
    },
    judge: { score: 80, strengths: ["Warm and direct."], issues: ["One stiff sentence."] },
    note: null,
  },
};
const scored = (over = {}) =>
  piece({
    seo_score: 81,
    voice_score: 70,
    variations: [{ id: "v1", label: "A", body: "Text", meta, is_selected: true, result_notes: null }],
    ...over,
  });

describe("the scores", () => {
  it("shows each score with the reasons behind it", () => {
    query = { data: scored(), isLoading: false, isError: false };
    view();
    const panel = screen.getByRole("region", { name: "Scores" });
    expect(panel).toHaveTextContent("SEO score81 / 100");
    expect(panel).toHaveTextContent("Voice score70 / 100");
    expect(within(panel).getByText("320 words (aim for 800 or more).")).toBeInTheDocument();
    expect(within(panel).getByText("6 / 15")).toBeInTheDocument();
    expect(within(panel).getByText(/Banned term "cheap" is used: …a cheap cup…/)).toBeInTheDocument();
    expect(within(panel).getByText('Required term "small batch" is missing.')).toBeInTheDocument();
    expect(within(panel).getByText("To fix: One stiff sentence.")).toBeInTheDocument();
  });

  it("never shows a number alone: without a saved breakdown it says so and how to get one", () => {
    query = {
      data: piece({ seo_score: 55, voice_score: 60 }),
      isLoading: false,
      isError: false,
    };
    view();
    const panel = screen.getByRole("region", { name: "Scores" });
    expect(within(panel).getByText(/No breakdown was saved for this score\. Check SEO/)).toBeInTheDocument();
    expect(within(panel).getByText(/Edit the text to score it again/)).toBeInTheDocument();
  });

  it("says when a piece has not been scored, and why the voice could not be", () => {
    query = {
      data: piece({
        variations: [
          { id: "v1", label: "A", body: "Text", meta: { voice: { note: "This client has no brand profile to score against." } }, is_selected: true, result_notes: null },
        ],
      }),
      isLoading: false,
      isError: false,
    };
    view();
    const panel = screen.getByRole("region", { name: "Scores" });
    expect(within(panel).getAllByText("Not scored")).toHaveLength(2);
    expect(within(panel).getByText("This client has no brand profile to score against.")).toBeInTheDocument();
    expect(within(panel).getByText(/has not been checked yet/)).toBeInTheDocument();
  });

  it("checks the SEO again on request", async () => {
    view();
    await userEvent.click(screen.getByRole("button", { name: "Check SEO" }));
    expect(analyse).toHaveBeenCalledTimes(1);
  });
});

const suggested = (body = "Text", over = {}) =>
  piece({
    variations: [
      {
        id: "v1",
        label: "A",
        body,
        meta: {
          seo: {
            score: 60,
            checks: [],
            titles: ["Cold brew at home: a short guide"],
            meta_descriptions: ["Learn cold brew at home with a few simple steps."],
            internal_links: [
              { url: "https://x.com/beans", title: "Our [best] beans", reason: 'Shares "brew" with this piece.' },
            ],
            note: null,
            ...over,
          },
        },
        is_selected: true,
        result_notes: null,
      },
    ],
  });

describe("the SEO suggestions", () => {
  it("applies a title, a meta description or a link in one click", async () => {
    query = { data: suggested("Steep it."), isLoading: false, isError: false };
    update.mockResolvedValue({});
    view();
    const box = screen.getByRole("region", { name: "SEO suggestions" });
    await userEvent.click(within(box).getByRole("button", { name: "Use this title" }));
    expect(update).toHaveBeenLastCalledWith({ title: "Cold brew at home: a short guide" });
    await userEvent.click(within(box).getByRole("button", { name: "Use this description" }));
    expect(update).toHaveBeenLastCalledWith({
      meta_description: "Learn cold brew at home with a few simple steps.",
    });
    await userEvent.click(within(box).getByRole("button", { name: "Insert link" }));
    expect(update).toHaveBeenLastCalledWith({ body: "Steep it.\n\n[Our best beans](https://x.com/beans)" });
    expect(toastSuccess).toHaveBeenCalledTimes(3);
  });

  it("leaves out a link the text already has", () => {
    query = { data: suggested("See [beans](https://x.com/beans)."), isLoading: false, isError: false };
    view();
    expect(screen.queryByRole("button", { name: "Insert link" })).not.toBeInTheDocument();
  });

  it("shows why proposals are missing, and offers no buttons to someone who cannot edit", () => {
    as("member", "someone-else");
    query = {
      data: suggested("Text", { note: "No model is set up.", titles: [] }),
      isLoading: false,
      isError: false,
    };
    view();
    const box = screen.getByRole("region", { name: "SEO suggestions" });
    expect(within(box).getByText("No model is set up.")).toBeInTheDocument();
    expect(within(box).getByText(/can't edit this piece/)).toBeInTheDocument();
    expect(within(box).queryByRole("button")).not.toBeInTheDocument();
  });

  it("is not shown when there is nothing to suggest", () => {
    query = { data: suggested("Text", { titles: [], meta_descriptions: [], internal_links: [] }), isLoading: false, isError: false };
    view();
    expect(screen.queryByRole("region", { name: "SEO suggestions" })).not.toBeInTheDocument();
  });

  it("tells the person when applying one fails", async () => {
    query = { data: suggested(), isLoading: false, isError: false };
    update.mockRejectedValue(new ApiError(409, "Conflict", "A published piece cannot be edited."));
    view();
    await userEvent.click(screen.getByRole("button", { name: "Use this title" }));
    expect(toastError).toHaveBeenCalledWith("A published piece cannot be edited.");
  });
});

const v = (label: string, over = {}) => ({
  id: `v-${label}`,
  label,
  body: `Text of ${label}`,
  meta: {} as Record<string, unknown>,
  is_selected: false,
  result_notes: null as string | null,
  ...over,
});
const withVariations = (variations: ReturnType<typeof v>[], over = {}) =>
  piece({ variations, ...over });

describe("the variations", () => {
  const three = () => [
    v("A", { is_selected: true }),
    v("B", { meta: { angle: "hook", title: "A bolder title", warnings: ["Check the figure 12."] } }),
    v("C", { meta: { angle: "tone" }, result_notes: "9 clicks" }),
  ];

  it("shows every version side by side with what it changes, and offers Mark winner on the others", () => {
    query = { data: withVariations(three()), isLoading: false, isError: false };
    view();
    const box = screen.getByRole("region", { name: "Variations" });
    expect(within(box).getAllByRole("heading", { level: 4 }).map((h) => h.textContent)).toEqual([
      "Variation A",
      "Variation B",
      "Variation C",
    ]);
    expect(within(box).getByText("Current text")).toBeInTheDocument();
    expect(within(box).getByText("Differs in its hook")).toBeInTheDocument();
    expect(within(box).getByText("A bolder title")).toBeInTheDocument();
    expect(within(box).getByText("Check the figure 12.")).toBeInTheDocument();
    expect(within(box).getAllByRole("button", { name: "Mark winner" })).toHaveLength(2);
  });

  it("marks a winner, and says an approved piece goes back to review", async () => {
    query = { data: withVariations(three(), { status: "approved" }), isLoading: false, isError: false };
    view();
    const second = screen.getAllByRole("button", { name: "Mark winner" })[0];
    expect(screen.getAllByText(/sends the approved piece back to review/)).toHaveLength(2);
    await userEvent.click(second);
    expect(select).toHaveBeenCalledWith("B", expect.anything());
  });

  it("writes more variations, up to the room left, and shows why fewer came back", async () => {
    query = { data: withVariations(three()), isLoading: false, isError: false };
    view();
    const count = screen.getByLabelText("How many more");
    expect(within(count).getAllByRole("option").map((o) => o.textContent)).toEqual(["1", "2"]);
    await userEvent.selectOptions(count, "2");
    await userEvent.click(screen.getByRole("button", { name: "Write variations" }));
    expect(create).toHaveBeenCalledWith(2, expect.anything());
    create.mock.calls[0][1].onSuccess({ note: "Stopped after 1 variation(s): no model is set up." });
    expect(await screen.findByText(/Stopped after 1 variation/)).toBeInTheDocument();
  });

  it("offers no way to add more when the piece has five", () => {
    query = {
      data: withVariations(["A", "B", "C", "D", "E"].map((l, i) => v(l, { is_selected: i === 0 }))),
      isLoading: false,
      isError: false,
    };
    view();
    expect(screen.queryByRole("button", { name: "Write variations" })).not.toBeInTheDocument();
  });

  it("records results by hand, and clears them when emptied", async () => {
    query = { data: withVariations(three()), isLoading: false, isError: false };
    record.mockResolvedValue({});
    view();
    await userEvent.type(screen.getByLabelText("Results for B"), "  12 clicks ");
    await userEvent.click(screen.getAllByRole("button", { name: "Save results" })[1]);
    expect(record).toHaveBeenLastCalledWith({ label: "B", result_notes: "12 clicks" });
    await userEvent.clear(screen.getByLabelText("Results for C"));
    await userEvent.click(screen.getAllByRole("button", { name: "Save results" })[2]);
    expect(record).toHaveBeenLastCalledWith({ label: "C", result_notes: null });
  });

  it("lets someone who cannot edit only read the results", () => {
    as("member", "not-the-author");
    query = { data: withVariations(three()), isLoading: false, isError: false };
    view();
    expect(screen.queryByRole("button", { name: "Mark winner" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Results for B")).not.toBeInTheDocument();
    expect(screen.getByText("Results: 9 clicks")).toBeInTheDocument();
  });

  it("lets the author record results after the piece is published, though not edit it", () => {
    as("member", "author");
    query = { data: withVariations(three(), { status: "published" }), isLoading: false, isError: false };
    view();
    expect(screen.getByLabelText("Results for B")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Mark winner" })).not.toBeInTheDocument();
  });
});

describe("the piece", () => {
  it("shows its title, kind, status, model, usage and cost", () => {
    view();
    expect(screen.getByRole("heading", { name: "Cold brew at home" })).toBeInTheDocument();
    expect(screen.getByText("Blog post")).toBeInTheDocument();
    expect(screen.getByText("Draft")).toBeInTheDocument();
    expect(screen.getByText(/gpt-4o-mini · 2,000 in \/ 1,000 out · \$0\.0009/)).toBeInTheDocument();
  });

  it("names a social post by its platform and says when the cost is unknown", () => {
    query = {
      data: piece({ type: "social", platform: "x", cost_usd: null }),
      isLoading: false,
      isError: false,
    };
    view();
    expect(screen.getByText("X post")).toBeInTheDocument();
    expect(screen.getByText(/Cost unknown/)).toBeInTheDocument();
  });

  it("fills the form from the selected variation", () => {
    view();
    expect(screen.getByLabelText("Title")).toHaveValue("Cold brew at home");
    expect(screen.getByLabelText("Target keyword")).toHaveValue("cold brew");
    expect(screen.getByLabelText("Text")).toHaveValue("## Intro\n\nSteep it slowly.");
  });

  it("lists what to check before using it, only when there is something", () => {
    const { unmount } = view();
    expect(screen.queryByText("Check before using this")).not.toBeInTheDocument();
    unmount();
    query = {
      data: piece({ warnings: ["The figure 63% does not appear in the sources."] }),
      isLoading: false,
      isError: false,
    };
    view();
    expect(screen.getByText("Check before using this")).toBeInTheDocument();
    expect(screen.getByText(/The figure 63%/)).toBeInTheDocument();
  });

  it("lists the sources used, or says none were", () => {
    const { unmount } = view();
    expect(screen.getByText("Sources used (0)")).toBeInTheDocument();
    expect(screen.getByText("No knowledge documents were used.")).toBeInTheDocument();
    unmount();
    query = {
      data: piece({ sources: [{ chunk_id: "k1", document_title: "Coffee page", excerpt: "Roasted in small batches." }] }),
      isLoading: false,
      isError: false,
    };
    view();
    expect(screen.getByText("Sources used (1)")).toBeInTheDocument();
    expect(screen.getByText("Coffee page")).toBeInTheDocument();
  });

  it("shows loading and error states, and always lets you go back", async () => {
    query = { isLoading: true, isError: false };
    const { unmount } = view();
    expect(screen.getByTestId("detail-skeleton")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /All content/ }));
    expect(onBack).toHaveBeenCalledTimes(1);
    unmount();
    query = { isLoading: false, isError: true };
    view();
    expect(screen.getByText(/couldn.t load this piece/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /All content/ })).toBeInTheDocument();
  });
});

describe("who can do what", () => {
  const state = (status: string, over = {}) => {
    query = { data: piece({ status, ...over }), isLoading: false, isError: false };
  };
  const has = (name: string | RegExp) => screen.queryByRole("button", { name }) !== null;

  it("lets an author edit and submit their own draft, and nothing more", () => {
    as("member", "author");
    state("draft");
    view();
    expect(screen.getByLabelText("Title")).not.toHaveAttribute("readonly");
    expect(has("Submit for review")).toBe(true);
    expect(has("Approve") || has("Request changes") || has(/Publish/)).toBe(false);
  });

  it("makes someone else's draft read-only for a member", () => {
    as("member", "peer");
    state("draft");
    view();
    expect(screen.getByLabelText("Title")).toHaveAttribute("readonly");
    expect(screen.getByLabelText("Text")).toHaveAttribute("readonly");
    expect(has("Save changes") || has("Submit for review")).toBe(false);
    expect(screen.getByRole("button", { name: "Text" })).toBeInTheDocument(); // not "Edit"
  });

  it("makes a submitted piece read-only for its author, who waits for a manager", () => {
    as("member", "author");
    state("review");
    view();
    expect(screen.getByLabelText("Title")).toHaveAttribute("readonly");
    expect(screen.getByText("Waiting for a manager to review this.")).toBeInTheDocument();
    expect(has("Approve")).toBe(false);
  });

  it("lets a manager submit, edit, approve or send back, whoever wrote it", () => {
    as("manager", "boss");
    state("draft");
    const { unmount } = view();
    expect(has("Submit for review")).toBe(true);
    expect(screen.getByLabelText("Title")).not.toHaveAttribute("readonly");
    unmount();
    state("review");
    view();
    expect(has("Approve") && has("Request changes")).toBe(true);
    expect(screen.getByLabelText("Title")).not.toHaveAttribute("readonly");
  });

  it("offers an admin the same as a manager", () => {
    as("admin", "boss");
    state("review");
    view();
    expect(has("Approve") && has("Request changes")).toBe(true);
  });

  it("offers Publish on an approved piece to a manager, and says why not to a member", () => {
    as("manager", "boss");
    state("approved");
    const { unmount } = view();
    expect(has(/Publish/)).toBe(true);
    expect(screen.getByText(/saving sends this back to review/i)).toBeInTheDocument();
    unmount();
    as("member", "author");
    view();
    expect(has(/Publish/)).toBe(false);
    expect(screen.getByText("Approved. A manager can publish it.")).toBeInTheDocument();
  });

  it("freezes a published piece for everyone, and links only to a real web address", () => {
    as("manager", "boss");
    state("published", { published_url: "https://example.com/post", published_at: "2026-12-02T09:00:00Z" });
    const { unmount } = view();
    expect(screen.getByLabelText("Text")).toHaveAttribute("readonly");
    const link = screen.getByRole("link", { name: "https://example.com/post" });
    expect(link).toHaveAttribute("href", "https://example.com/post");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    unmount();
    state("published", { published_url: "javascript:alert(1)" });
    view();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });
});

describe("publishing to WordPress", () => {
  const state = (status: string, over = {}) => {
    query = { data: piece({ status, ...over }), isLoading: false, isError: false };
  };
  const has = (name: string | RegExp) => screen.queryByRole("button", { name }) !== null;
  const draft = {
    destination: "wordpress", mode: "draft", status: "draft", post_id: 90,
    link: "https://blog.example.com/?p=90",
    edit_url: "https://blog.example.com/wp-admin/post.php?post=90&action=edit",
    warnings: [], at: "2026-12-10T10:00:00Z",
  };

  it("asks for the WordPress connection only for a manager looking at an approved blog post", () => {
    const asked = (role: Role, status: string, type = "blog") => {
      integrationsEnabled.mockClear();
      as(role, "boss");
      state(status, { type });
      view().unmount();
      return integrationsEnabled.mock.calls.map((c) => c[0]);
    };
    expect(asked("manager", "approved")).toContain(true);
    expect(asked("admin", "approved")).toContain(true);
    expect(asked("member", "approved")).not.toContain(true);
    expect(asked("manager", "review")).not.toContain(true);
    expect(asked("manager", "approved", "social")).not.toContain(true);
  });

  it("offers WordPress in the publish dialog when the site is connected", async () => {
    integrations.data = [
      { provider: "wordpress", status: "connected", label: "blog.example.com", last_error: null, connected_at: "2026-12-01T10:00:00Z" },
    ];
    as("manager", "boss");
    state("approved");
    view();
    await userEvent.click(screen.getByRole("button", { name: /Publish/ }));
    expect(screen.getByRole("radio", { name: "WordPress" })).toBeChecked();
    expect(screen.getByText(/Send it to blog\.example\.com/)).toBeInTheDocument();
    integrations.data = [];
  });

  it("says a draft is waiting in WordPress, with a link to open it, and keeps Publish", () => {
    as("manager", "boss");
    state("approved", { publication: draft });
    view();
    expect(screen.getByText(/Saved as a draft in WordPress/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open it in WordPress" })).toHaveAttribute(
      "href", draft.edit_url,
    );
    expect(has(/Publish/)).toBe(true);
  });

  it("does not claim a draft once the piece is published, or for a piece that never went to WordPress", () => {
    as("manager", "boss");
    state("published", { publication: { ...draft, mode: "publish", status: "publish" }, published_url: "https://blog.example.com/p/" });
    const { unmount } = view();
    expect(screen.queryByText(/Saved as a draft/)).not.toBeInTheDocument();
    unmount();
    state("approved", { publication: null });
    view();
    expect(screen.queryByText(/Saved as a draft/)).not.toBeInTheDocument();
  });
});

describe("editing", () => {
  it("saves only what changed, then says so", async () => {
    update.mockResolvedValue({});
    view();
    expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
    const title = screen.getByLabelText("Title");
    await userEvent.clear(title);
    await userEvent.type(title, "  Cold brew, done right ");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(update).toHaveBeenCalledWith({ title: "Cold brew, done right" });
    expect(toastSuccess).toHaveBeenCalledWith("Saved");
  });

  it("sends the keyword and the text too when they change", async () => {
    update.mockResolvedValue({});
    view();
    await userEvent.type(screen.getByLabelText("Target keyword"), " tips");
    await userEvent.type(screen.getByLabelText("Text"), " More.");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(update).toHaveBeenCalledWith({
      target_keyword: "cold brew tips",
      body: "## Intro\n\nSteep it slowly. More.",
    });
  });

  it("shows the reason when an edit is refused, and keeps what was typed", async () => {
    update.mockRejectedValue(new ApiError(409, "Conflict", "A published piece cannot be edited."));
    view();
    await userEvent.type(screen.getByLabelText("Title"), "!");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("A published piece cannot be edited.")).toBeInTheDocument();
    expect(screen.getByLabelText("Title")).toHaveValue("Cold brew at home!");
  });
});

describe("the review steps", () => {
  const as_ = (status: string) => {
    query = { data: piece({ status }), isLoading: false, isError: false };
  };

  it.each([
    ["draft", "Submit for review", "submit"],
    ["review", "Approve", "approve"],
    ["review", "Request changes", "request-changes"],
  ])("a %s piece: %s sends the %s step", async (status, label, action) => {
    act.mockResolvedValue({});
    as_(status);
    view();
    await userEvent.click(screen.getByRole("button", { name: label }));
    expect(act).toHaveBeenCalledWith({ action, published_url: undefined });
  });

  it("shows why a step was refused", async () => {
    act.mockRejectedValue(new ApiError(409, "Conflict", "Only a piece in review can be approved; this piece is draft."));
    as_("review");
    view();
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(await screen.findByText(/only a piece in review can be approved/i)).toBeInTheDocument();
  });

  it("publishes with an address, or without one", async () => {
    act.mockResolvedValue({});
    as_("approved");
    view();
    await userEvent.click(screen.getByRole("button", { name: /Publish/ }));
    await userEvent.click(screen.getByRole("button", { name: "Mark as published" }));
    expect(act).toHaveBeenLastCalledWith({ action: "publish", published_url: undefined });
    await userEvent.click(screen.getByRole("button", { name: /Publish/ }));
    await userEvent.type(screen.getByLabelText("Address (optional)"), "  https://example.com/post ");
    await userEvent.click(screen.getByRole("button", { name: "Mark as published" }));
    expect(act).toHaveBeenLastCalledWith({ action: "publish", published_url: "https://example.com/post" });
  });

  it("refuses an address that is not a web address, without calling the API", async () => {
    as_("approved");
    view();
    await userEvent.click(screen.getByRole("button", { name: /Publish/ }));
    await userEvent.type(screen.getByLabelText("Address (optional)"), "javascript:alert(1)");
    await userEvent.click(screen.getByRole("button", { name: "Mark as published" }));
    expect(screen.getByText(/starting with http/i)).toBeInTheDocument();
    expect(act).not.toHaveBeenCalled();
  });
});

describe("the preview", () => {
  it("shows the server's sanitised page in a frame that can run nothing", async () => {
    view();
    expect(previewEnabled).not.toHaveBeenCalledWith(true); // nothing is fetched until it is asked for
    await userEvent.click(screen.getByRole("button", { name: "Preview" }));
    const frame = screen.getByTitle("Preview of Cold brew at home");
    expect(frame.tagName).toBe("IFRAME");
    expect(frame).toHaveAttribute("sandbox", ""); // no scripts, no forms, no same-origin
    expect(frame).toHaveAttribute("srcdoc", "<!doctype html><p>Rendered</p>");
  });

  it("says the preview is the saved version when there are unsaved changes", async () => {
    view();
    await userEvent.type(screen.getByLabelText("Title"), "!");
    await userEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(screen.getByText("The preview shows the saved version.")).toBeInTheDocument();
  });

  it("shows loading and error states, and goes back to editing", async () => {
    preview = { isLoading: true, isError: false };
    view();
    await userEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(screen.getByTestId("preview-skeleton")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(screen.getByLabelText("Title")).toBeInTheDocument();
  });

  it("reports a preview that could not load", async () => {
    preview = { isLoading: false, isError: true };
    view();
    await userEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(screen.getByText(/couldn.t load the preview/i)).toBeInTheDocument();
  });
});

describe("export", () => {
  it("copies the text of the selected variation", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    view();
    await userEvent.click(within(screen.getByRole("group", { name: "Export" })).getByRole("button", { name: "Copy text" }));
    expect(writeText).toHaveBeenCalledWith("## Intro\n\nSteep it slowly.");
    expect(toastSuccess).toHaveBeenCalledWith("Text copied");
  });

  it("says so when the text cannot be copied", async () => {
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: vi.fn().mockRejectedValue(new Error("denied")) },
      configurable: true,
    });
    view();
    await userEvent.click(screen.getByRole("button", { name: "Copy text" }));
    expect(toastError).toHaveBeenCalledWith(expect.stringMatching(/could not copy/i));
  });

  it("downloads Markdown and HTML, and reports a failure", async () => {
    download.mockResolvedValueOnce(undefined).mockResolvedValueOnce(undefined);
    view();
    await userEvent.click(screen.getByRole("button", { name: "Markdown" }));
    await userEvent.click(screen.getByRole("button", { name: "HTML" }));
    expect(download.mock.calls).toEqual([["ct1", "md"], ["ct1", "html"]]);
    download.mockRejectedValueOnce(new ApiError(404, "Not Found", "Content not found."));
    await userEvent.click(screen.getByRole("button", { name: "Markdown" }));
    expect(toastError).toHaveBeenCalledWith("Content not found.");
  });
});
