import { insertMention, mentionAt, mentionedIds, splitMentions } from "@/lib/mentions";

describe("mentionAt", () => {
  it("finds the @word the caret is in", () => {
    expect(mentionAt("hi @sa", 6)).toEqual({ start: 3, query: "sa" });
    expect(mentionAt("@", 1)).toEqual({ start: 0, query: "" });
    expect(mentionAt("a\n@k", 4)).toEqual({ start: 2, query: "k" });
  });

  it("ignores an @ inside a word or an email, and a finished mention", () => {
    expect(mentionAt("mail me at sam@x.test", 21)).toBeNull();
    expect(mentionAt("hi @sam and more", 16)).toBeNull();
    expect(mentionAt("no at sign", 5)).toBeNull();
  });

  it("only looks before the caret", () => {
    expect(mentionAt("@sam later", 3)).toEqual({ start: 0, query: "sa" });
  });
});

describe("insertMention", () => {
  it("replaces the token with the name and moves the caret after it", () => {
    const token = { start: 3, query: "sa" };
    expect(insertMention("hi @sa there", token, 6, "sam@x.test")).toEqual({
      text: "hi @sam@x.test  there",
      caret: 15,
    });
  });
});

describe("mentionedIds", () => {
  it("keeps only the people whose @name is still in the text", () => {
    const picked = new Map([
      ["sam@x.test", "u1"],
      ["kim@x.test", "u2"],
    ]);
    expect(mentionedIds("hello @sam@x.test", picked)).toEqual(["u1"]);
    expect(mentionedIds("nobody", picked)).toEqual([]);
  });
});

describe("splitMentions", () => {
  it("marks the mentioned names and leaves the rest as text", () => {
    expect(splitMentions("hi @sam@x.test, ok? @everyone", ["sam@x.test"])).toEqual([
      { text: "hi ", mention: false },
      { text: "@sam@x.test", mention: true },
      { text: ", ok? @everyone", mention: false },
    ]);
  });

  it("returns the body whole when nobody was mentioned, and never reads markup", () => {
    expect(splitMentions("<b>x</b>", [])).toEqual([{ text: "<b>x</b>", mention: false }]);
  });
});
