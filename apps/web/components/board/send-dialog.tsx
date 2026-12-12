"use client";

import Link from "next/link";
import { useState } from "react";
import { FormError } from "@/components/auth/auth-card";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/problem";
import { useIntegrations } from "@/lib/queries/integrations";
import type { BoardTask } from "@/lib/queries/tasks";
import {
  useAsanaProjects,
  usePushCards,
  useTrelloBoards,
  useTrelloLists,
  type CardResult,
  type PushChoice,
  type PushProvider,
} from "@/lib/queries/task-push";

const LEGEND = "font-mono text-[11px] uppercase tracking-[0.14em] text-muted-foreground";
const SELECT = "h-11 rounded-md border bg-transparent px-3 text-sm";
const TOOLS: { provider: PushProvider; name: string; chooses: string }[] = [
  { provider: "trello", name: "Trello", chooses: "list" },
  { provider: "asana", name: "Asana", chooses: "project" },
];
const isWebAddress = (url: string | null): url is string => !!url && /^https:\/\/\S+$/.test(url);
const detail = (e: unknown) =>
  e instanceof ApiError ? e.detail : "Something went wrong. Please try again.";

function Picker({
  id,
  label,
  query,
  value,
  onChange,
}: {
  id: string;
  label: string;
  query: { isLoading: boolean; isError: boolean; error: unknown; data?: PushChoice[] };
  value: string;
  onChange: (id: string) => void;
}) {
  if (query.isLoading) return <Skeleton data-testid={`${id}-skeleton`} className="h-11 w-full" />;
  if (query.isError)
    return <p className="text-sm text-muted-foreground">Couldn&apos;t load the {label} ({detail(query.error)}).</p>;
  if (!query.data?.length) return <p className="text-sm text-muted-foreground">There is no {label} to choose.</p>;
  return (
    <div className="flex flex-col gap-2">
      <Label htmlFor={id}>{label[0].toUpperCase() + label.slice(1)}</Label>
      <select id={id} className={SELECT} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="" className="bg-background">Choose…</option>
        {query.data.map((c) => (
          <option key={c.id} value={c.id} className="bg-background">{c.name}</option>
        ))}
      </select>
    </div>
  );
}

function Results({
  results,
  titles,
  busy,
  onRetry,
  onClose,
}: {
  results: CardResult[];
  titles: Map<string, string>;
  busy: boolean;
  onRetry: () => void;
  onClose: () => void;
}) {
  const count = (s: CardResult["status"]) => results.filter((r) => r.status === s).length;
  const failed = count("failed");
  return (
    <>
      <DialogHeader>
        <DialogTitle>{failed === results.length ? "Nothing was sent" : "Cards sent"}</DialogTitle>
        <DialogDescription role="status">
          {count("pushed")} sent
          {count("already") > 0 && `, ${count("already")} already sent before`}
          {failed > 0 && `, ${failed} failed`}.
        </DialogDescription>
      </DialogHeader>
      <ul className="flex max-h-72 flex-col gap-2 overflow-y-auto text-sm">
        {results.map((r) => (
          <li key={r.task_id} className="flex flex-col gap-0.5">
            <span className="font-medium">{titles.get(r.task_id) ?? "A card"}</span>
            {r.status === "failed" ? (
              <span className="text-destructive">Failed: {r.error}</span>
            ) : (
              <span className="text-muted-foreground">
                {r.status === "pushed" ? "Sent" : "Already sent"}
                {isWebAddress(r.external_url) && (
                  <>
                    {" · "}
                    <a href={r.external_url} target="_blank" rel="noopener noreferrer" className="underline underline-offset-4">
                      Open it
                    </a>
                  </>
                )}
              </span>
            )}
          </li>
        ))}
      </ul>
      <DialogFooter>
        {failed > 0 && (
          <Button type="button" variant="outline" disabled={busy} onClick={onRetry}>
            {busy ? "Sending…" : `Try the failed ${failed === 1 ? "card" : "cards"} again`}
          </Button>
        )}
        <Button onClick={onClose}>Done</Button>
      </DialogFooter>
    </>
  );
}

/** Sends cards to Trello (a list) or Asana (a project). A tool that is not connected is shown
 * but cannot be chosen, with the way to connect it. Sending the same cards again is safe: cards
 * already sent are reported, not sent twice. */
export function SendDialog({ tasks, onClose }: { tasks: BoardTask[]; onClose: () => void }) {
  const connections = useIntegrations(true);
  const push = usePushCards();
  const usable = (p: PushProvider) =>
    connections.data?.find((c) => c.provider === p)?.status === "connected";
  const [chosen, setChosen] = useState<PushProvider | null>(null);
  const [boardId, setBoardId] = useState("");
  const [target, setTarget] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [results, setResults] = useState<CardResult[] | null>(null);
  const provider = chosen ?? TOOLS.find((t) => usable(t.provider))?.provider ?? null;

  const boards = useTrelloBoards(provider === "trello");
  const lists = useTrelloLists(provider === "trello" && boardId ? boardId : null);
  const projects = useAsanaProjects(provider === "asana");
  const titles = new Map(tasks.map((t) => [t.id, t.title]));

  function choose(p: PushProvider) {
    setChosen(p);
    setBoardId("");
    setTarget("");
  }

  async function send(ids: string[]) {
    if (!provider || !target) return;
    setError(null);
    try {
      const out = await push.mutateAsync({ provider, target, taskIds: ids });
      setResults((before) => [
        ...(before ?? []).filter((r) => !out.some((o) => o.task_id === r.task_id)),
        ...out,
      ]);
    } catch (err) {
      setError(detail(err));
    }
  }

  const sending = push.isPending;
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        {results ? (
          <Results
            results={results}
            titles={titles}
            busy={sending}
            onClose={onClose}
            onRetry={() => {
              const again = results.filter((r) => r.status === "failed").map((r) => r.task_id);
              setResults((r) => r!.filter((x) => x.status !== "failed"));
              void send(again);
            }}
          />
        ) : (
          <>
            <DialogHeader>
              <DialogTitle>Send to…</DialogTitle>
              <DialogDescription>
                {tasks.length === 1 ? `“${tasks[0].title}”` : `${tasks.length} cards`} will be copied to the tool you
                choose. They stay on this board, and nothing is brought back.
              </DialogDescription>
            </DialogHeader>
            <form
              noValidate
              onSubmit={(e) => {
                e.preventDefault();
                void send(tasks.map((t) => t.id));
              }}
              className="flex flex-col gap-4"
            >
              <fieldset className="flex flex-col gap-2">
                <legend className={LEGEND}>Where</legend>
                {TOOLS.map((t) => (
                  <label key={t.provider} className="flex min-h-9 cursor-pointer items-center gap-3 text-sm has-[:disabled]:cursor-not-allowed has-[:disabled]:opacity-60">
                    <input
                      type="radio"
                      name="provider"
                      className="size-4"
                      disabled={!usable(t.provider)}
                      checked={provider === t.provider}
                      onChange={() => choose(t.provider)}
                    />
                    {t.name}
                    {!connections.isLoading && !usable(t.provider) && (
                      <span className="text-muted-foreground">(not connected)</span>
                    )}
                  </label>
                ))}
              </fieldset>
              {!connections.isLoading && !provider && (
                <p className="text-sm text-muted-foreground">
                  Connect Trello or Asana to send cards.{" "}
                  <Link href="/settings/integrations" className="underline underline-offset-4">
                    Open Integrations
                  </Link>
                </p>
              )}
              {provider === "trello" && (
                <>
                  <Picker id="board" label="board" query={boards} value={boardId} onChange={(id) => { setBoardId(id); setTarget(""); }} />
                  {boardId && <Picker id="list" label="list" query={lists} value={target} onChange={setTarget} />}
                </>
              )}
              {provider === "asana" && <Picker id="project" label="project" query={projects} value={target} onChange={setTarget} />}
              {sending && (
                <p role="status" className="text-sm text-muted-foreground">
                  {push.progress?.message ?? "Sending…"}
                </p>
              )}
              <FormError message={error} />
              <DialogFooter>
                <Button type="button" variant="outline" onClick={onClose}>
                  Cancel
                </Button>
                <Button type="submit" disabled={!provider || !target || sending}>
                  {sending ? "Sending…" : `Send ${tasks.length === 1 ? "card" : `${tasks.length} cards`}`}
                </Button>
              </DialogFooter>
            </form>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
