"use client";

import { useId, useLayoutEffect, useRef, useState } from "react";
import { FormError } from "@/components/auth/auth-card";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api/problem";
import { useSession } from "@/lib/auth/session-store";
import { insertMention, mentionAt, mentionedIds, splitMentions } from "@/lib/mentions";
import {
  COMMENT_LIMIT,
  useComments,
  useDeleteComment,
  useEditComment,
  usePostComment,
  type TaskComment,
} from "@/lib/queries/comments";
import type { Assignee } from "@/lib/queries/tasks";

const message = (e: unknown) =>
  e instanceof ApiError ? e.detail : "Something went wrong. Please try again.";

/**
 * A text box where typing `@` offers the workspace's members (arrow keys and Enter, or the
 * mouse). The person picked is remembered by id, because the API takes ids and never reads names
 * out of the text.
 */
function Composer({
  label,
  initial = "",
  initialIds = [],
  people,
  submitLabel,
  busy,
  error,
  onSubmit,
  onCancel,
}: {
  label: string;
  initial?: string;
  initialIds?: string[];
  people: Assignee[];
  submitLabel: string;
  busy: boolean;
  error: string | null;
  onSubmit: (body: string, mentions: string[]) => Promise<boolean>;
  onCancel?: () => void;
}) {
  const id = useId();
  const listId = `${id}-people`;
  const box = useRef<HTMLTextAreaElement>(null);
  // Where the caret goes once the picked name is in the box; set after the render, not later.
  const nextCaret = useRef<number | null>(null);
  const [text, setText] = useState(initial);
  const [caret, setCaret] = useState(initial.length);
  const [active, setActive] = useState(0);
  const [dismissed, setDismissed] = useState(false);
  const [picked, setPicked] = useState(
    () =>
      new Map(
        people.filter((p) => initialIds.includes(p.user_id)).map((p) => [p.email, p.user_id]),
      ),
  );

  const token = dismissed ? null : mentionAt(text, caret);
  const matches = token
    ? people.filter((p) => p.email.toLowerCase().includes(token.query.toLowerCase())).slice(0, 6)
    : [];
  const open = token !== null && matches.length > 0;
  const current = Math.min(active, matches.length - 1);

  useLayoutEffect(() => {
    if (nextCaret.current === null) return;
    box.current?.setSelectionRange(nextCaret.current, nextCaret.current);
    nextCaret.current = null;
  }, [text]);

  function pick(person: Assignee) {
    if (!token) return;
    const next = insertMention(text, token, caret, person.email);
    setText(next.text);
    setCaret(next.caret);
    setPicked(new Map(picked).set(person.email, person.user_id));
    setActive(0);
    nextCaret.current = next.caret;
  }

  function onKeyDown(e: React.KeyboardEvent) {
    if (!open) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const step = e.key === "ArrowDown" ? 1 : -1;
      setActive((current + step + matches.length) % matches.length);
    } else if (e.key === "Enter" || e.key === "Tab") {
      e.preventDefault();
      pick(matches[current]);
    } else if (e.key === "Escape") {
      e.stopPropagation(); // closes the list, not the card
      setDismissed(true);
    }
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!text.trim()) return;
    if (await onSubmit(text.trim(), mentionedIds(text, picked))) {
      setText("");
      setCaret(0);
      setPicked(new Map());
    }
  }

  return (
    <form noValidate onSubmit={submit} className="flex flex-col gap-2">
      <Label htmlFor={id}>{label}</Label>
      <div>
        <Textarea
          id={id}
          ref={box}
          role="combobox"
          aria-expanded={open}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={open ? `${listId}-${current}` : undefined}
          aria-describedby={`${id}-hint`}
          maxLength={4000}
          value={text}
          onKeyDown={onKeyDown}
          onChange={(e) => {
            setText(e.target.value);
            setCaret(e.target.selectionStart);
            setDismissed(false);
            setActive(0);
          }}
          onSelect={(e) => setCaret(e.currentTarget.selectionStart)}
        />
        {open && (
          <ul
            id={listId}
            role="listbox"
            aria-label="People to mention"
            className="mt-1 max-h-48 overflow-auto rounded-md border bg-background p-1"
          >
            {matches.map((p, i) => (
              <li
                key={p.user_id}
                id={`${listId}-${i}`}
                role="option"
                aria-selected={i === current}
                className={`cursor-pointer rounded px-2 py-1.5 text-sm ${i === current ? "bg-muted" : ""}`}
                // mousedown, not click, so the box keeps focus and its caret
                onMouseDown={(e) => {
                  e.preventDefault();
                  pick(p);
                }}
              >
                {p.email}
              </li>
            ))}
          </ul>
        )}
      </div>
      <p id={`${id}-hint`} className="text-xs text-muted-foreground">
        Type @ to mention a teammate. Comments are plain text.
      </p>
      <FormError message={error} />
      <div className="flex justify-end gap-2">
        {onCancel && (
          <Button type="button" variant="outline" onClick={onCancel}>
            Cancel
          </Button>
        )}
        <Button type="submit" disabled={busy || !text.trim()}>
          {busy ? "Saving…" : submitLabel}
        </Button>
      </div>
    </form>
  );
}

function Body({ comment, people }: { comment: TaskComment; people: Assignee[] }) {
  const names = people.filter((p) => comment.mentions.includes(p.user_id)).map((p) => p.email);
  return (
    <p className="whitespace-pre-wrap break-words text-sm">
      {splitMentions(comment.body, names).map((s, i) =>
        s.mention ? (
          <strong key={i} className="font-medium text-primary">
            {s.text}
          </strong>
        ) : (
          <span key={i}>{s.text}</span>
        ),
      )}
    </p>
  );
}

/** A card's conversation: the thread, then a box to add to it. */
export function Comments({
  taskId,
  people,
  canModerate,
}: {
  taskId: string;
  people: Assignee[];
  canModerate: boolean;
}) {
  const me = useSession((s) => s.me?.user_id);
  const comments = useComments(taskId);
  const post = usePostComment(taskId);
  const edit = useEditComment(taskId);
  const remove = useDeleteComment(taskId);
  const [editing, setEditing] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const who = new Map(people.map((p) => [p.user_id, p.email]));

  async function run(action: () => Promise<unknown>) {
    setError(null);
    try {
      await action();
      return true;
    } catch (e) {
      setError(message(e));
      return false;
    }
  }

  return (
    <section aria-labelledby="card-comments" className="mt-2 flex flex-col gap-4 border-t pt-4">
      <h3 id="card-comments" className="text-sm font-medium">
        Comments
      </h3>
      {comments.isPending ? (
        <p role="status" className="text-sm text-muted-foreground">
          Loading comments…
        </p>
      ) : comments.isError ? (
        <p role="alert" className="text-sm text-destructive">
          Could not load the comments.
        </p>
      ) : comments.data.items.length === 0 ? (
        <p className="text-sm text-muted-foreground">No comments yet.</p>
      ) : (
        <ul className="flex flex-col gap-3">
          {comments.data.items.map((c) => (
            <li key={c.id} className="flex flex-col gap-1">
              <p className="text-xs text-muted-foreground">
                {(c.author_id && who.get(c.author_id)) || "Former member"} ·{" "}
                <time dateTime={c.created_at}>{new Date(c.created_at).toLocaleString()}</time>
                {c.edited_at && " · edited"}
              </p>
              {editing === c.id ? (
                <Composer
                  label="Edit comment"
                  initial={c.body}
                  initialIds={c.mentions}
                  people={people}
                  submitLabel="Save comment"
                  busy={edit.isPending}
                  error={error}
                  onCancel={() => setEditing(null)}
                  onSubmit={async (body, mentions) => {
                    const ok = await run(() => edit.mutateAsync({ id: c.id, body, mentions }));
                    if (ok) setEditing(null);
                    return ok;
                  }}
                />
              ) : (
                <>
                  <Body comment={c} people={people} />
                  {(canModerate || c.author_id === me) && (
                    <div className="flex gap-3 text-xs">
                      <button
                        type="button"
                        className="underline"
                        onClick={() => setEditing(c.id)}
                        aria-label={`Edit comment by ${(c.author_id && who.get(c.author_id)) || "a former member"}`}
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        className="underline"
                        disabled={remove.isPending}
                        onClick={() => run(() => remove.mutateAsync(c.id))}
                        aria-label={`Delete comment by ${(c.author_id && who.get(c.author_id)) || "a former member"}`}
                      >
                        Delete
                      </button>
                    </div>
                  )}
                </>
              )}
            </li>
          ))}
        </ul>
      )}
      {comments.data?.more && (
        <p className="text-xs text-muted-foreground">
          Showing the first {COMMENT_LIMIT} comments.
        </p>
      )}
      <Composer
        label="Add a comment"
        people={people}
        submitLabel="Post comment"
        busy={post.isPending}
        error={editing ? null : error}
        onSubmit={(body, mentions) => run(() => post.mutateAsync({ body, mentions }))}
      />
    </section>
  );
}
