"use client";

import { ArrowLeft } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { FormError } from "@/components/auth/auth-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { ScorePanel } from "@/components/content/score-panel";
import { SeoSuggestions } from "@/components/content/seo-suggestions";
import { VariationsPanel } from "@/components/content/variations-panel";
import { downloadContent } from "@/lib/api/content-export";
import { ApiError } from "@/lib/api/problem";
import { useSession } from "@/lib/auth/session-store";
import {
  PLATFORM_LABELS,
  useContent,
  useContentAction,
  useContentPreview,
  useUpdateContent,
  type ContentAction,
  type ContentDetail,
  type ContentStatus,
} from "@/lib/queries/content";
import { formatCost } from "@/lib/usage";

const LABEL = "font-mono text-[11px] uppercase tracking-[0.14em] text-muted-foreground";
export const STATUS_LABEL: Record<ContentStatus, string> = {
  draft: "Draft",
  review: "In review",
  approved: "Approved",
  published: "Published",
};

const detail = (e: unknown) =>
  e instanceof ApiError ? e.detail : "Something went wrong. Please try again.";
const selectedText = (piece: ContentDetail) =>
  (piece.variations.find((v) => v.is_selected) ?? piece.variations[0])?.body ?? "";
// Only a web address is shown as a link, whatever the stored value is.
const isWebAddress = (url: string | null): url is string => !!url && /^https?:\/\/\S+$/.test(url);

function PublishDialog({
  onClose,
  onPublish,
  busy,
}: {
  onClose: () => void;
  onPublish: (url: string | undefined) => void;
  busy: boolean;
}) {
  const [url, setUrl] = useState("");
  const [error, setError] = useState<string | null>(null);

  function submit(e: React.FormEvent) {
    e.preventDefault();
    const address = url.trim();
    if (address && !/^https?:\/\/\S+$/.test(address)) {
      setError("Enter a web address starting with http:// or https://, or leave it empty.");
      return;
    }
    onPublish(address || undefined);
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Mark as published</DialogTitle>
          <DialogDescription>
            Record where it went live, if you know. Publishing straight to a website comes later.
          </DialogDescription>
        </DialogHeader>
        <form noValidate onSubmit={submit} className="flex flex-col gap-4">
          <div className="flex flex-col gap-2">
            <Label htmlFor="published-url">Address (optional)</Label>
            <Input
              id="published-url"
              placeholder="https://"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
            />
          </div>
          <FormError message={error} />
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy}>
              {busy ? "Publishing…" : "Mark as published"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function Preview({ piece }: { piece: ContentDetail }) {
  const preview = useContentPreview(piece.id, true);
  if (preview.isLoading) return <Skeleton data-testid="preview-skeleton" className="h-64 w-full" />;
  if (preview.isError)
    return <p className="text-sm text-muted-foreground">Couldn&apos;t load the preview.</p>;
  return (
    // No scripts, no forms and no same-origin access, whatever the page says: a second lock
    // behind the server's allow-list.
    <iframe
      title={`Preview of ${piece.title}`}
      sandbox=""
      srcDoc={preview.data}
      className="h-[28rem] w-full rounded-md border bg-white"
    />
  );
}

function Editor({ piece, canEdit }: { piece: ContentDetail; canEdit: boolean }) {
  const update = useUpdateContent(piece.id, piece.client_id);
  const saved = { title: piece.title, keyword: piece.target_keyword, body: selectedText(piece) };
  const [title, setTitle] = useState(saved.title);
  const [keyword, setKeyword] = useState(saved.keyword);
  const [body, setBody] = useState(saved.body);
  const [mode, setMode] = useState<"edit" | "preview">("edit");
  const [error, setError] = useState<string | null>(null);
  const changed =
    title.trim() !== saved.title || keyword.trim() !== saved.keyword || body.trim() !== saved.body;

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    // Only what changed is sent, so the audit log records what was actually edited.
    const patch: { title?: string; target_keyword?: string; body?: string } = {};
    if (title.trim() !== saved.title) patch.title = title.trim();
    if (keyword.trim() !== saved.keyword) patch.target_keyword = keyword.trim();
    if (body.trim() !== saved.body) patch.body = body.trim();
    try {
      await update.mutateAsync(patch);
      toast.success("Saved");
    } catch (err) {
      setError(detail(err));
    }
  }

  return (
    <form noValidate onSubmit={save} aria-label="Edit content" className="flex flex-col gap-4">
      <div role="group" aria-label="View" className="flex gap-2">
        {(["edit", "preview"] as const).map((m) => (
          <Button
            key={m}
            type="button"
            size="sm"
            variant={mode === m ? "default" : "outline"}
            aria-pressed={mode === m}
            className="cursor-pointer"
            onClick={() => setMode(m)}
          >
            {m === "edit" ? (canEdit ? "Edit" : "Text") : "Preview"}
          </Button>
        ))}
      </div>
      {mode === "preview" ? (
        <>
          {changed && (
            <p className="text-sm text-muted-foreground">The preview shows the saved version.</p>
          )}
          <Preview piece={piece} />
        </>
      ) : (
        <>
          <div className="flex flex-col gap-2">
            <Label htmlFor="content-title" className={LABEL}>
              Title
            </Label>
            <Input
              id="content-title"
              value={title}
              readOnly={!canEdit}
              onChange={(e) => setTitle(e.target.value)}
            />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="content-keyword" className={LABEL}>
              Target keyword
            </Label>
            <Input
              id="content-keyword"
              value={keyword}
              readOnly={!canEdit}
              onChange={(e) => setKeyword(e.target.value)}
            />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="content-body" className={LABEL}>
              Text
            </Label>
            <Textarea
              id="content-body"
              rows={piece.type === "blog" ? 18 : 8}
              className="font-mono text-sm"
              value={body}
              readOnly={!canEdit}
              onChange={(e) => setBody(e.target.value)}
            />
          </div>
          {canEdit && (
            <div className="flex flex-wrap items-center gap-3">
              <Button type="submit" disabled={!changed || update.isPending}>
                {update.isPending ? "Saving…" : "Save changes"}
              </Button>
              {piece.status === "approved" && (
                <span className="text-sm text-muted-foreground">
                  Saving sends this back to review, because the approval no longer matches.
                </span>
              )}
            </div>
          )}
        </>
      )}
      <FormError message={error} />
    </form>
  );
}

function Actions({ piece, canManage, isAuthor }: { piece: ContentDetail; canManage: boolean; isAuthor: boolean }) {
  const act = useContentAction(piece.id, piece.client_id);
  const [error, setError] = useState<string | null>(null);
  const [publishing, setPublishing] = useState(false);

  async function run(action: ContentAction, published_url?: string) {
    setError(null);
    try {
      await act.mutateAsync({ action, published_url });
      setPublishing(false);
    } catch (err) {
      setError(detail(err));
    }
  }

  const buttons: React.ReactNode[] = [];
  const add = (label: string, action: ContentAction, variant: "default" | "outline" = "default") =>
    buttons.push(
      <Button key={action} variant={variant} disabled={act.isPending} onClick={() => run(action)}>
        {label}
      </Button>,
    );
  if (piece.status === "draft" && (canManage || isAuthor)) add("Submit for review", "submit");
  if (piece.status === "review" && canManage) {
    add("Approve", "approve");
    add("Request changes", "request-changes", "outline");
  }
  if (piece.status === "approved" && canManage) {
    buttons.push(
      <Button key="publish" disabled={act.isPending} onClick={() => setPublishing(true)}>
        Publish…
      </Button>,
    );
  }

  const waiting =
    piece.status === "review" && !canManage
      ? "Waiting for a manager to review this."
      : piece.status === "approved" && !canManage
        ? "Approved. A manager can publish it."
        : null;

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-3">
        {buttons}
        {waiting && <p className="text-sm text-muted-foreground">{waiting}</p>}
        {piece.status === "published" && (
          <p className="text-sm">
            Published
            {piece.published_at && ` on ${new Date(piece.published_at).toLocaleDateString()}`}
            {isWebAddress(piece.published_url) && (
              <>
                {" at "}
                <a
                  href={piece.published_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="underline underline-offset-4"
                >
                  {piece.published_url}
                </a>
              </>
            )}
            .
          </p>
        )}
      </div>
      <FormError message={error} />
      {publishing && (
        <PublishDialog
          busy={act.isPending}
          onClose={() => setPublishing(false)}
          onPublish={(url) => run("publish", url)}
        />
      )}
    </div>
  );
}

function ExportMenu({ piece }: { piece: ContentDetail }) {
  async function copy() {
    try {
      await navigator.clipboard.writeText(selectedText(piece));
      toast.success("Text copied");
    } catch {
      toast.error("Could not copy. Select the text and copy it by hand.");
    }
  }
  async function download(format: "md" | "html") {
    try {
      await downloadContent(piece.id, format);
    } catch (err) {
      toast.error(detail(err));
    }
  }
  return (
    <div role="group" aria-label="Export" className="flex flex-wrap items-center gap-2">
      <span className={LABEL}>Export</span>
      <Button variant="outline" size="sm" onClick={copy}>
        Copy text
      </Button>
      <Button variant="outline" size="sm" onClick={() => download("md")}>
        Markdown
      </Button>
      <Button variant="outline" size="sm" onClick={() => download("html")}>
        HTML
      </Button>
    </div>
  );
}

export function ContentDetailView({ contentId, onBack }: { contentId: string; onBack: () => void }) {
  const me = useSession((s) => s.me);
  const { data: piece, isLoading, isError } = useContent(contentId);
  const back = (
    <Button variant="ghost" size="sm" className="w-fit gap-1.5" onClick={onBack}>
      <ArrowLeft className="size-4" /> All content
    </Button>
  );

  if (isLoading)
    return (
      <div className="flex flex-col gap-4">
        {back}
        <Skeleton data-testid="detail-skeleton" className="h-64 w-full" />
      </div>
    );
  if (isError || !piece || !me)
    return (
      <div className="flex flex-col gap-4">
        {back}
        <p className="text-sm text-muted-foreground">Couldn&apos;t load this piece. Try again later.</p>
      </div>
    );

  const canManage = me.role === "admin" || me.role === "manager";
  const isAuthor = piece.created_by === me.user_id;
  const canEdit = piece.status !== "published" && (canManage || (isAuthor && piece.status === "draft"));
  const kind = piece.type === "blog" ? "Blog post" : `${PLATFORM_LABELS[piece.platform ?? "x"]} post`;
  // The form starts again from what the server has whenever that changes under it.
  const formKey = [piece.id, piece.status, piece.title, piece.target_keyword, selectedText(piece)].join("\u0000");

  return (
    <div className="flex max-w-3xl flex-col gap-6">
      {back}
      <header className="flex flex-col gap-2">
        <h2 className="font-heading text-2xl font-semibold leading-tight">{piece.title}</h2>
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <Badge variant="outline">{kind}</Badge>
          <Badge variant={piece.status === "approved" || piece.status === "published" ? "default" : "secondary"}>
            {STATUS_LABEL[piece.status]}
          </Badge>
          <span>
            {piece.model_used} · {piece.tokens_in.toLocaleString("en-US")} in /{" "}
            {piece.tokens_out.toLocaleString("en-US")} out ·{" "}
            {piece.cost_usd === null ? "Cost unknown" : formatCost(piece.cost_usd)}
          </span>
        </div>
      </header>

      <Actions piece={piece} canManage={canManage} isAuthor={isAuthor} />

      {piece.warnings.length > 0 && (
        <section aria-labelledby="warnings-heading" className="rounded-md border border-border p-3">
          <h3 id="warnings-heading" className="mb-1 text-sm font-medium">
            Check before using this
          </h3>
          <ul className="list-disc pl-5 text-sm text-muted-foreground">
            {piece.warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </section>
      )}

      <ScorePanel piece={piece} />

      <SeoSuggestions piece={piece} canEdit={canEdit} />

      <Editor key={formKey} piece={piece} canEdit={canEdit} />

      <VariationsPanel piece={piece} canEdit={canEdit} canRecord={canManage || isAuthor} />

      <ExportMenu piece={piece} />

      <details className="text-sm">
        <summary className="w-fit cursor-pointer text-muted-foreground underline underline-offset-4">
          Sources used ({piece.sources.length})
        </summary>
        {piece.sources.length === 0 ? (
          <p className="mt-2 text-muted-foreground">No knowledge documents were used.</p>
        ) : (
          <ul className="mt-2 flex flex-col gap-2">
            {piece.sources.map((s) => (
              <li key={s.chunk_id}>
                <span className="font-medium">{s.document_title}</span>
                <span className="block text-muted-foreground">{s.excerpt}</span>
              </li>
            ))}
          </ul>
        )}
      </details>
    </div>
  );
}
