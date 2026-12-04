/** The `@` picker's text rules, kept apart from the component so they can be tested alone.
 * A mention is picked from the member list and stored as an id; the text only shows `@email`. */

export type MentionToken = { start: number; query: string };

/** The `@word` the caret is in, or null. A `@` counts only at the start or after whitespace,
 * so the `@` inside an email address never opens the picker. */
export function mentionAt(text: string, caret: number): MentionToken | null {
  const before = text.slice(0, caret);
  const start = before.lastIndexOf("@");
  if (start < 0) return null;
  if (start > 0 && !/\s/.test(before[start - 1])) return null;
  const query = before.slice(start + 1);
  return /\s/.test(query) ? null : { start, query };
}

/** Puts `@name ` where the token was. Returns the new text and where the caret goes. */
export function insertMention(text: string, token: MentionToken, caret: number, name: string) {
  const inserted = `@${name} `;
  return {
    text: text.slice(0, token.start) + inserted + text.slice(caret),
    caret: token.start + inserted.length,
  };
}

/** The ids to send: every person picked whose `@name` is still in the text. */
export function mentionedIds(text: string, picked: Map<string, string>): string[] {
  return [...picked].filter(([name]) => text.includes(`@${name}`)).map(([, id]) => id);
}

export type Segment = { text: string; mention: boolean };

/** Splits a comment into plain text and `@name` runs for the names that were mentioned. Done on
 * the client from the stored list, so the body itself stays plain text. */
export function splitMentions(body: string, names: string[]): Segment[] {
  const found = names.filter(Boolean).map((n) => n.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (found.length === 0) return [{ text: body, mention: false }];
  const parts = body.split(new RegExp(`(@(?:${found.join("|")}))`, "g"));
  return parts
    .filter((p) => p !== "")
    .map((p) => ({ text: p, mention: p.startsWith("@") && names.includes(p.slice(1)) }));
}
