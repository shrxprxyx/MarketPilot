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
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/problem";
import type { Integration } from "@/lib/integrations";
import { usePublishToWordPress, type ContentDetail, type Publication } from "@/lib/queries/content";
import { useWordPressCategories } from "@/lib/queries/integrations";

const LEGEND = "font-mono text-[11px] uppercase tracking-[0.14em] text-muted-foreground";
// Only a web address is shown as a link, whatever the stored value is.
const isWebAddress = (url: string | null | undefined): url is string =>
  !!url && /^https?:\/\/\S+$/.test(url);
const detail = (e: unknown) =>
  e instanceof ApiError ? e.detail : "Something went wrong. Please try again.";

function Result({ publication, onClose }: { publication: Publication; onClose: () => void }) {
  const live = publication.status === "publish";
  const draft = publication.mode === "draft" && publication.status === "draft";
  return (
    <>
      <DialogHeader>
        <DialogTitle>{live ? "Published to WordPress" : draft ? "Draft saved in WordPress" : "Sent to WordPress"}</DialogTitle>
        <DialogDescription>
          {live
            ? "The post is live."
            : draft
              ? "Review it in WordPress, then publish it there or from here."
              : `WordPress saved the post as ${publication.status}, not live.`}
        </DialogDescription>
      </DialogHeader>
      <p className="text-sm">
        {live && isWebAddress(publication.link) && (
          <a href={publication.link} target="_blank" rel="noopener noreferrer" className="underline underline-offset-4">
            View the post
          </a>
        )}
        {!live && isWebAddress(publication.edit_url) && (
          <a href={publication.edit_url} target="_blank" rel="noopener noreferrer" className="underline underline-offset-4">
            Open it in WordPress
          </a>
        )}
      </p>
      {publication.warnings.length > 0 && (
        <ul className="list-disc pl-5 text-sm text-muted-foreground">
          {publication.warnings.map((w) => <li key={w}>{w}</li>)}
        </ul>
      )}
      <DialogFooter>
        <Button onClick={onClose}>Done</Button>
      </DialogFooter>
    </>
  );
}

function Categories({
  chosen,
  onChange,
}: {
  chosen: number[];
  onChange: (ids: number[]) => void;
}) {
  const categories = useWordPressCategories(true);
  if (categories.isLoading) return <Skeleton data-testid="categories-skeleton" className="h-16 w-full" />;
  if (categories.isError)
    return (
      <p className="text-sm text-muted-foreground">
        Couldn&apos;t load the categories ({detail(categories.error)}). You can still publish without one.
      </p>
    );
  if (!categories.data?.length)
    return <p className="text-sm text-muted-foreground">This site has no categories yet.</p>;
  return (
    <div className="grid gap-1 sm:grid-cols-2">
      {categories.data.map((c) => (
        <label key={c.id} className="flex min-h-9 cursor-pointer items-center gap-3 text-sm">
          <input
            type="checkbox"
            className="size-4 cursor-pointer"
            checked={chosen.includes(c.id)}
            onChange={() => onChange(chosen.includes(c.id) ? chosen.filter((i) => i !== c.id) : [...chosen, c.id])}
          />
          {c.name}
        </label>
      ))}
    </div>
  );
}

/** Publishes an approved piece. For a blog post with a working WordPress connection the choice is
 * WordPress (a draft to review, or live, in the categories picked) or "I did it myself"; anything
 * else can only record that a person published it. */
export function PublishDialog({
  piece,
  wordpress,
  onClose,
  onManual,
  busy,
}: {
  piece: ContentDetail;
  /** The agency's WordPress connection, if it has one. */
  wordpress: Integration | undefined;
  onClose: () => void;
  onManual: (url: string | undefined) => void;
  busy: boolean;
}) {
  const send = usePublishToWordPress(piece.id, piece.client_id);
  const isBlog = piece.type === "blog";
  const usable = isBlog && wordpress?.status === "connected";
  const [destination, setDestination] = useState<"wordpress" | "manual">(usable ? "wordpress" : "manual");
  const [mode, setMode] = useState<"draft" | "publish">("draft");
  const [categoryIds, setCategoryIds] = useState<number[]>([]);
  const [url, setUrl] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<Publication | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (destination === "wordpress") {
      try {
        const updated = await send.mutateAsync({ mode, category_ids: categoryIds });
        if (updated.publication) setResult(updated.publication);
        else onClose();
      } catch (err) {
        setError(detail(err));
      }
      return;
    }
    const address = url.trim();
    if (address && !/^https?:\/\/\S+$/.test(address)) {
      setError("Enter a web address starting with http:// or https://, or leave it empty.");
      return;
    }
    onManual(address || undefined);
  }

  const working = send.isPending || busy;
  const label =
    destination === "manual"
      ? "Mark as published"
      : mode === "draft"
        ? "Save draft in WordPress"
        : "Publish to WordPress";

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        {result ? (
          <Result publication={result} onClose={onClose} />
        ) : (
          <>
            <DialogHeader>
              <DialogTitle>Publish</DialogTitle>
              <DialogDescription>
                {usable
                  ? `Send it to ${wordpress?.label ?? "your WordPress site"}, or record that you published it yourself.`
                  : "Record where it went live, if you know."}
              </DialogDescription>
            </DialogHeader>
            <form noValidate onSubmit={submit} className="flex flex-col gap-4">
              {isBlog && !usable && (
                <p className="text-sm text-muted-foreground">
                  {wordpress
                    ? "WordPress needs to be connected again before you can publish to it."
                    : "Connect WordPress to publish straight to your site."}{" "}
                  <Link href="/settings/integrations" className="underline underline-offset-4">
                    Open Integrations
                  </Link>
                </p>
              )}
              {usable && (
                <fieldset className="flex flex-col gap-2">
                  <legend className={LEGEND}>Where</legend>
                  <label className="flex min-h-9 cursor-pointer items-center gap-3 text-sm">
                    <input type="radio" name="destination" className="size-4" checked={destination === "wordpress"} onChange={() => setDestination("wordpress")} />
                    WordPress
                  </label>
                  <label className="flex min-h-9 cursor-pointer items-center gap-3 text-sm">
                    <input type="radio" name="destination" className="size-4" checked={destination === "manual"} onChange={() => setDestination("manual")} />
                    I published it myself
                  </label>
                </fieldset>
              )}
              {destination === "wordpress" ? (
                <>
                  <fieldset className="flex flex-col gap-2">
                    <legend className={LEGEND}>How</legend>
                    <label className="flex min-h-9 cursor-pointer items-center gap-3 text-sm">
                      <input type="radio" name="mode" className="size-4" checked={mode === "draft"} onChange={() => setMode("draft")} />
                      Save as a draft to review in WordPress
                    </label>
                    <label className="flex min-h-9 cursor-pointer items-center gap-3 text-sm">
                      <input type="radio" name="mode" className="size-4" checked={mode === "publish"} onChange={() => setMode("publish")} />
                      Publish now
                    </label>
                  </fieldset>
                  <fieldset className="flex flex-col gap-2">
                    <legend className={LEGEND}>Categories</legend>
                    <Categories chosen={categoryIds} onChange={setCategoryIds} />
                  </fieldset>
                </>
              ) : (
                <div className="flex flex-col gap-2">
                  <Label htmlFor="published-url">Address (optional)</Label>
                  <Input id="published-url" placeholder="https://" value={url} onChange={(e) => setUrl(e.target.value)} />
                </div>
              )}
              <FormError message={error} />
              <DialogFooter>
                <Button type="button" variant="outline" onClick={onClose}>
                  Cancel
                </Button>
                <Button type="submit" disabled={working}>
                  {working ? "Publishing…" : label}
                </Button>
              </DialogFooter>
            </form>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
