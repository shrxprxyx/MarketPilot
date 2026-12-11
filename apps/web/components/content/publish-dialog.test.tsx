import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { PublishDialog } from "@/components/content/publish-dialog";
import { ApiError } from "@/lib/api/problem";
import type { Integration } from "@/lib/integrations";
import type { ContentDetail, Publication } from "@/lib/queries/content";

const send = vi.fn();
let categories: { data?: { id: number; name: string }[]; isLoading: boolean; isError: boolean; error?: unknown } = {
  data: [{ id: 1, name: "News" }, { id: 4, name: "Tips" }], isLoading: false, isError: false,
};
let sending = false;
vi.mock("@/lib/queries/content", () => ({
  usePublishToWordPress: () => ({ mutateAsync: (...a: unknown[]) => send(...a), isPending: sending }),
}));
vi.mock("@/lib/queries/integrations", () => ({ useWordPressCategories: () => categories }));

const piece = (over: Partial<ContentDetail> = {}) =>
  ({ id: "ct1", client_id: "c1", type: "blog", title: "Cold brew", status: "approved", ...over }) as ContentDetail;
const connection = (over: Partial<Integration> = {}): Integration => ({
  provider: "wordpress", status: "connected", label: "blog.example.com", last_error: null,
  connected_at: "2026-12-01T10:00:00Z", ...over,
});
const publication = (over: Partial<Publication> = {}): Publication => ({
  destination: "wordpress", mode: "draft", status: "draft", post_id: 90,
  link: "https://blog.example.com/?p=90", edit_url: "https://blog.example.com/wp-admin/post.php?post=90&action=edit",
  warnings: [], at: "2026-12-10T10:00:00Z", ...over,
});

const onClose = vi.fn();
const onManual = vi.fn();
// `null` is a site with no WordPress connection (an omitted value would take the default).
const open = (p = piece(), wordpress: Integration | null = connection()) =>
  render(<PublishDialog piece={p} wordpress={wordpress ?? undefined} onClose={onClose} onManual={onManual} busy={false} />);

beforeEach(() => {
  [send, onClose, onManual].forEach((m) => m.mockReset());
  sending = false;
  categories = { data: [{ id: 1, name: "News" }, { id: 4, name: "Tips" }], isLoading: false, isError: false };
});

describe("with WordPress connected", () => {
  it("offers WordPress first, as a draft, naming the site", () => {
    open();
    expect(screen.getByText(/Send it to blog\.example\.com/)).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "WordPress" })).toBeChecked();
    expect(screen.getByRole("radio", { name: /Save as a draft/ })).toBeChecked();
    expect(screen.getByRole("button", { name: "Save draft in WordPress" })).toBeInTheDocument();
  });

  it("saves a draft in the chosen categories and then shows where to review it", async () => {
    send.mockResolvedValue({ publication: publication() });
    const user = userEvent.setup();
    open();
    await user.click(screen.getByRole("checkbox", { name: "News" }));
    await user.click(screen.getByRole("checkbox", { name: "Tips" }));
    await user.click(screen.getByRole("checkbox", { name: "News" })); // changed my mind
    await user.click(screen.getByRole("button", { name: "Save draft in WordPress" }));
    expect(send).toHaveBeenCalledWith({ mode: "draft", category_ids: [4] });
    expect(await screen.findByText("Draft saved in WordPress")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Open it in WordPress" });
    expect(link).toHaveAttribute("href", expect.stringContaining("action=edit"));
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(onManual).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Done" }));
    expect(onClose).toHaveBeenCalled();
  });

  it("publishes live and links to the post", async () => {
    send.mockResolvedValue({ publication: publication({ mode: "publish", status: "publish" }) });
    const user = userEvent.setup();
    open();
    await user.click(screen.getByRole("radio", { name: "Publish now" }));
    await user.click(screen.getByRole("button", { name: "Publish to WordPress" }));
    expect(send).toHaveBeenCalledWith({ mode: "publish", category_ids: [] });
    expect(await screen.findByText("Published to WordPress")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View the post" })).toHaveAttribute("href", "https://blog.example.com/?p=90");
  });

  it("says plainly when WordPress did not make the post live, and shows the warnings", async () => {
    send.mockResolvedValue({
      publication: publication({
        mode: "publish", status: "pending",
        warnings: ["SEO plugin fields (Yoast SEO) were not accepted by this site."],
      }),
    });
    const user = userEvent.setup();
    open();
    await user.click(screen.getByRole("radio", { name: "Publish now" }));
    await user.click(screen.getByRole("button", { name: "Publish to WordPress" }));
    expect(await screen.findByText("Sent to WordPress")).toBeInTheDocument();
    expect(screen.getByText("WordPress saved the post as pending, not live.")).toBeInTheDocument();
    expect(screen.getByText(/SEO plugin fields \(Yoast SEO\)/)).toBeInTheDocument();
  });

  it("shows only a real web address as a link", async () => {
    send.mockResolvedValue({ publication: publication({ edit_url: "javascript:alert(1)" }) });
    const user = userEvent.setup();
    open();
    await user.click(screen.getByRole("button", { name: "Save draft in WordPress" }));
    await screen.findByText("Draft saved in WordPress");
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("shows what went wrong, stays open, and can be tried again", async () => {
    send.mockRejectedValueOnce(new ApiError(502, "Bad Gateway", "WordPress answered with an error (500)."));
    const user = userEvent.setup();
    open();
    await user.click(screen.getByRole("button", { name: "Save draft in WordPress" }));
    expect(await screen.findByText("WordPress answered with an error (500).")).toBeInTheDocument();
    send.mockResolvedValueOnce({ publication: publication() });
    await user.click(screen.getByRole("button", { name: "Save draft in WordPress" }));
    expect(await screen.findByText("Draft saved in WordPress")).toBeInTheDocument();
    expect(send).toHaveBeenCalledTimes(2);
  });

  it("can still publish when the categories cannot be loaded", async () => {
    categories = { isLoading: false, isError: true, error: new ApiError(502, "Bad Gateway", "Could not reach the site.") };
    send.mockResolvedValue({ publication: publication() });
    const user = userEvent.setup();
    open();
    expect(screen.getByText(/Couldn't load the categories \(Could not reach the site\.\)/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save draft in WordPress" }));
    expect(send).toHaveBeenCalledWith({ mode: "draft", category_ids: [] });
  });

  it("shows a skeleton while the categories load and a note when the site has none", () => {
    categories = { isLoading: true, isError: false };
    const { unmount } = open();
    expect(screen.getByTestId("categories-skeleton")).toBeInTheDocument();
    unmount();
    categories = { data: [], isLoading: false, isError: false };
    open();
    expect(screen.getByText("This site has no categories yet.")).toBeInTheDocument();
  });

  it("lets a person say they published it themselves instead", async () => {
    const user = userEvent.setup();
    open();
    await user.click(screen.getByRole("radio", { name: "I published it myself" }));
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Address (optional)"), "https://example.com/post");
    await user.click(screen.getByRole("button", { name: "Mark as published" }));
    expect(onManual).toHaveBeenCalledWith("https://example.com/post");
    expect(send).not.toHaveBeenCalled();
  });
});

describe("without a usable WordPress", () => {
  it("is the old manual dialog when WordPress is not connected, with a way to connect it", async () => {
    const user = userEvent.setup();
    open(piece(), null);
    expect(screen.getByText(/Connect WordPress to publish straight to your site\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open Integrations" })).toHaveAttribute("href", "/settings/integrations");
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Mark as published" }));
    expect(onManual).toHaveBeenCalledWith(undefined);
  });

  it("says when the connection needs renewing and does not offer it", () => {
    open(piece(), connection({ status: "needs_reconnect" }));
    expect(screen.getByText(/needs to be connected again/)).toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: "WordPress" })).not.toBeInTheDocument();
  });

  it("never mentions WordPress for a social post", () => {
    open(piece({ type: "social" }), connection());
    expect(screen.queryByText(/WordPress/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Mark as published" })).toBeInTheDocument();
  });

  it("refuses an address that is not a web address without calling anyone", async () => {
    const user = userEvent.setup();
    open(piece(), null);
    await user.type(screen.getByLabelText("Address (optional)"), "javascript:alert(1)");
    await user.click(screen.getByRole("button", { name: "Mark as published" }));
    expect(await screen.findByText(/Enter a web address/)).toBeInTheDocument();
    expect(onManual).not.toHaveBeenCalled();
  });

  it("closes from Cancel", async () => {
    await userEvent.setup().click((open(), screen.getByRole("button", { name: "Cancel" })));
    expect(onClose).toHaveBeenCalled();
  });
});

describe("while it works", () => {
  it("disables the button and says so", () => {
    sending = true;
    open();
    expect(within(screen.getByRole("dialog")).getByRole("button", { name: "Publishing…" })).toBeDisabled();
  });

  it("goes back to the page if the answer carries no publication", async () => {
    send.mockResolvedValue({ publication: null });
    const user = userEvent.setup();
    open();
    await user.click(screen.getByRole("button", { name: "Save draft in WordPress" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });
});
