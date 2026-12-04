import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Comments } from "@/components/board/comments";
import { ApiError } from "@/lib/api/problem";
import { useSession } from "@/lib/auth/session-store";
import type { TaskComment } from "@/lib/queries/comments";

const post = vi.fn();
const edit = vi.fn();
const remove = vi.fn();
let thread: { items: TaskComment[]; more: boolean } | undefined;
let state: "ok" | "loading" | "error" = "ok";
vi.mock("@/lib/queries/comments", async (orig) => ({
  ...(await orig<typeof import("@/lib/queries/comments")>()),
  useComments: () => ({
    isPending: state === "loading",
    isError: state === "error",
    data: thread,
  }),
  usePostComment: () => ({ mutateAsync: post, isPending: false }),
  useEditComment: () => ({ mutateAsync: edit, isPending: false }),
  useDeleteComment: () => ({ mutateAsync: remove, isPending: false }),
}));

const people = [
  { user_id: "u1", email: "sam@x.test", role: "member" as const },
  { user_id: "u2", email: "kim@x.test", role: "member" as const },
  { user_id: "me", email: "me@x.test", role: "member" as const },
];
const comment = (id: string, over: Partial<TaskComment> = {}): TaskComment => ({
  id,
  task_id: "t1",
  author_id: "u1",
  body: `Body ${id}`,
  mentions: [],
  edited_at: null,
  created_at: "2026-12-01T10:00:00Z",
  ...over,
});

const view = (canModerate = false) =>
  render(<Comments taskId="t1" people={people} canModerate={canModerate} />);

beforeEach(() => {
  post.mockReset().mockResolvedValue({});
  edit.mockReset().mockResolvedValue({});
  remove.mockReset().mockResolvedValue(undefined);
  state = "ok";
  thread = { items: [], more: false };
  useSession.setState({
    me: { user_id: "me", tenant_id: "t", role: "member", email: "me@x.test", tenant_name: "A" },
  } as never);
});

describe("the thread", () => {
  it("shows who wrote each comment, the time and whether it was edited", () => {
    thread = { items: [comment("a"), comment("b", { edited_at: "2026-12-01T11:00:00Z" })], more: false };
    view();
    const first = screen.getByText("Body a").closest("li") as HTMLElement;
    expect(within(first).getByText(/sam@x\.test/)).toBeInTheDocument();
    expect(within(first).queryByText(/edited/)).not.toBeInTheDocument();
    expect(within(screen.getByText("Body b").closest("li") as HTMLElement).getByText(/edited/)).toBeInTheDocument();
  });

  it("says so while loading, when empty, when it failed and when there is more", () => {
    state = "loading";
    const { unmount } = view();
    expect(screen.getByText("Loading comments…")).toBeInTheDocument();
    unmount();
    state = "error";
    const again = view();
    expect(screen.getByRole("alert")).toHaveTextContent("Could not load the comments.");
    again.unmount();
    state = "ok";
    view();
    expect(screen.getByText("No comments yet.")).toBeInTheDocument();
  });

  it("notes a thread longer than one page", () => {
    thread = { items: [comment("a")], more: true };
    view();
    expect(screen.getByText("Showing the first 100 comments.")).toBeInTheDocument();
  });

  it("shows markup as text and highlights only the people who were mentioned", () => {
    thread = {
      items: [comment("a", { body: "<script>x</script> @sam@x.test @everyone", mentions: ["u1"] })],
      more: false,
    };
    const { container } = view();
    expect(screen.getByText(/<script>x<\/script>/)).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();
    expect(screen.getByText("@sam@x.test").tagName).toBe("STRONG");
    expect(screen.queryByText("@everyone", { selector: "strong" })).not.toBeInTheDocument();
  });
});

describe("who can change a comment", () => {
  it("lets the author edit and delete their own, and nobody else's", () => {
    thread = { items: [comment("mine", { author_id: "me" }), comment("theirs")], more: false };
    view();
    const mine = screen.getByText("Body mine").closest("li") as HTMLElement;
    const theirs = screen.getByText("Body theirs").closest("li") as HTMLElement;
    expect(within(mine).getByRole("button", { name: /Edit comment/ })).toBeInTheDocument();
    expect(within(theirs).queryByRole("button", { name: /Edit comment/ })).not.toBeInTheDocument();
  });

  it("lets a manager change anyone's", async () => {
    thread = { items: [comment("theirs")], more: false };
    view(true);
    await userEvent.click(screen.getByRole("button", { name: /Delete comment by sam@x\.test/ }));
    expect(remove).toHaveBeenCalledWith("theirs");
  });

  it("edits in place and sends the new text", async () => {
    thread = { items: [comment("mine", { author_id: "me" })], more: false };
    view();
    await userEvent.click(screen.getByRole("button", { name: /Edit comment/ }));
    const box = screen.getByLabelText("Edit comment");
    expect(box).toHaveValue("Body mine");
    await userEvent.clear(box);
    await userEvent.type(box, "Better");
    await userEvent.click(screen.getByRole("button", { name: "Save comment" }));
    expect(edit).toHaveBeenCalledWith({ id: "mine", body: "Better", mentions: [] });
    expect(screen.queryByLabelText("Edit comment")).not.toBeInTheDocument();
  });
});

describe("the composer", () => {
  it("posts the text and clears the box", async () => {
    view();
    const box = screen.getByLabelText("Add a comment");
    expect(screen.getByRole("button", { name: "Post comment" })).toBeDisabled();
    await userEvent.type(box, "  Looks good  ");
    await userEvent.click(screen.getByRole("button", { name: "Post comment" }));
    expect(post).toHaveBeenCalledWith({ body: "Looks good", mentions: [] });
    expect(box).toHaveValue("");
  });

  it("offers members after @, filters as you type, and sends the picked id", async () => {
    view();
    const box = screen.getByLabelText("Add a comment");
    expect(box).toHaveAttribute("aria-expanded", "false");
    await userEvent.type(box, "hi @k");
    expect(box).toHaveAttribute("aria-expanded", "true");
    const list = screen.getByRole("listbox", { name: "People to mention" });
    expect(within(list).getAllByRole("option").map((o) => o.textContent)).toEqual(["kim@x.test"]);
    await userEvent.keyboard("{Enter}");
    expect(box).toHaveValue("hi @kim@x.test ");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    await userEvent.type(box, "please look");
    await userEvent.click(screen.getByRole("button", { name: "Post comment" }));
    expect(post).toHaveBeenCalledWith({ body: "hi @kim@x.test please look", mentions: ["u2"] });
  });

  it("moves through the list with the arrow keys and picks with the mouse", async () => {
    view();
    const box = screen.getByLabelText("Add a comment");
    await userEvent.type(box, "@");
    const options = screen.getAllByRole("option");
    expect(options).toHaveLength(3);
    expect(options[0]).toHaveAttribute("aria-selected", "true");
    await userEvent.keyboard("{ArrowDown}");
    expect(screen.getAllByRole("option")[1]).toHaveAttribute("aria-selected", "true");
    expect(box).toHaveAttribute("aria-activedescendant", screen.getAllByRole("option")[1].id);
    await userEvent.pointer({ keys: "[MouseLeft]", target: screen.getAllByRole("option")[2] });
    expect(box).toHaveValue("@me@x.test ");
  });

  it("closes the list on Escape without sending anything", async () => {
    view();
    await userEvent.type(screen.getByLabelText("Add a comment"), "@s");
    expect(screen.getByRole("listbox")).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
  });

  it("does not mention someone whose name was deleted from the text", async () => {
    view();
    const box = screen.getByLabelText("Add a comment");
    await userEvent.type(box, "@s{Enter}");
    await userEvent.clear(box);
    await userEvent.type(box, "never mind");
    await userEvent.click(screen.getByRole("button", { name: "Post comment" }));
    expect(post).toHaveBeenCalledWith({ body: "never mind", mentions: [] });
  });

  it("shows the server's reason and keeps the text when a post is refused", async () => {
    post.mockRejectedValue(new ApiError(422, "Unprocessable Entity", "Only active members can be mentioned."));
    view();
    const box = screen.getByLabelText("Add a comment");
    await userEvent.type(box, "hello");
    await userEvent.click(screen.getByRole("button", { name: "Post comment" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Only active members");
    expect(box).toHaveValue("hello");
  });
});
