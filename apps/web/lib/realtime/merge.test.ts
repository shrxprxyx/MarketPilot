import { mergeCard, removeCard } from "@/lib/realtime/merge";
import type { BoardData, BoardTask } from "@/lib/queries/tasks";

const card = (over: Partial<BoardTask>): BoardTask =>
  ({
    id: "a",
    client_id: "c1",
    title: "A",
    status: "todo",
    priority: "p3",
    assignee_id: null,
    position: 1024,
    version: 1,
    links: [],
    ...over,
  }) as BoardTask;

const data = (...items: BoardTask[]): BoardData => ({ items, more: false });

describe("mergeCard", () => {
  it("replaces a card with a higher version and puts it in its new column", () => {
    const start = data(card({ id: "a" }), card({ id: "b", position: 2048 }));
    const next = mergeCard(start, card({ id: "a", status: "doing", version: 2 }), {});
    expect(next.items.map((t) => [t.id, t.status])).toEqual([
      ["b", "todo"],
      ["a", "doing"],
    ]);
  });

  it("ignores a stale or repeated event, so a newer card is never overwritten", () => {
    const start = data(card({ version: 3, title: "new" }));
    expect(mergeCard(start, card({ version: 2, title: "old" }), {})).toBe(start);
    expect(mergeCard(start, card({ version: 3, title: "same" }), {})).toBe(start);
  });

  it("adds a new card in position order within its column", () => {
    const start = data(card({ id: "a", position: 1024 }), card({ id: "c", position: 3072 }));
    const next = mergeCard(start, card({ id: "b", position: 2048 }), {});
    expect(next.items.map((t) => t.id)).toEqual(["a", "b", "c"]);
  });

  it("keeps a card out of a filtered view it does not fit, and drops one that left it", () => {
    const filters = { client_id: "c1" };
    const empty = data();
    expect(mergeCard(empty, card({ client_id: "c2" }), filters)).toEqual(empty);
    const held = data(card({ client_id: "c1", version: 1 }));
    expect(mergeCard(held, card({ client_id: "c2", version: 2 }), filters).items).toEqual([]);
  });
});

describe("removeCard", () => {
  it("removes the card, and leaves the same object when it was not there", () => {
    const start = data(card({ id: "a" }));
    expect(removeCard(start, "a").items).toEqual([]);
    expect(removeCard(start, "zzz")).toBe(start);
  });
});
