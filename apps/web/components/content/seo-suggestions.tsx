"use client";

import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api/problem";
import { useUpdateContent, type ContentDetail, type ContentPatch, type SeoAnalysis } from "@/lib/queries/content";

/** The markdown for a link, with the brackets of the page's title made safe. */
const linkMarkdown = (title: string, url: string) => `[${title.replace(/[[\]]/g, "")}](${url})`;

function Item({
  children,
  action,
  onUse,
  busy,
}: {
  children: React.ReactNode;
  action: string | null;
  onUse: () => void;
  busy: boolean;
}) {
  return (
    <li className="flex flex-col gap-1 rounded-md border border-border p-2 sm:flex-row sm:items-start sm:justify-between">
      <div className="text-sm">{children}</div>
      {action && (
        <Button type="button" variant="outline" size="sm" className="w-fit shrink-0" disabled={busy} onClick={onUse}>
          {action}
        </Button>
      )}
    </li>
  );
}

/** What to change to raise the SEO score (FR-CON-03), each one applied in a click. */
export function SeoSuggestions({ piece, canEdit }: { piece: ContentDetail; canEdit: boolean }) {
  const update = useUpdateContent(piece.id, piece.client_id);
  const variation = piece.variations.find((v) => v.is_selected) ?? piece.variations[0];
  const seo = variation?.meta.seo as Partial<SeoAnalysis> | undefined;
  const titles = seo?.titles ?? [];
  const descriptions = seo?.meta_descriptions ?? [];
  const body = variation?.body ?? "";
  // A link the text already has is done, even if it was suggested before it was added.
  const links = (seo?.internal_links ?? []).filter((l) => !body.includes(l.url));
  if (!seo || (titles.length + descriptions.length + links.length === 0 && !seo.note)) return null;

  const apply = async (patch: ContentPatch, done: string) => {
    try {
      await update.mutateAsync(patch);
      toast.success(done);
    } catch (e) {
      toast.error(e instanceof ApiError ? e.detail : "Something went wrong. Please try again.");
    }
  };
  const use = (label: string) => (canEdit ? label : null);

  return (
    <section aria-labelledby="suggestions-heading" className="flex flex-col gap-4 rounded-md border border-border p-3">
      <h3 id="suggestions-heading" className="text-sm font-medium">
        SEO suggestions
      </h3>
      {!canEdit && <p className="text-sm text-muted-foreground">You can&apos;t edit this piece, so these are for reference.</p>}
      {seo.note && <p className="text-sm text-muted-foreground">{seo.note}</p>}
      {titles.length > 0 && (
        <div className="flex flex-col gap-2">
          <h4 className="text-sm font-medium">Titles</h4>
          <ul className="flex flex-col gap-2">
            {titles.map((t) => (
              <Item key={t} action={use("Use this title")} busy={update.isPending} onUse={() => apply({ title: t }, "Title updated.")}>
                {t} <span className="text-muted-foreground">({t.length} characters)</span>
              </Item>
            ))}
          </ul>
        </div>
      )}
      {descriptions.length > 0 && (
        <div className="flex flex-col gap-2">
          <h4 className="text-sm font-medium">Meta descriptions</h4>
          <ul className="flex flex-col gap-2">
            {descriptions.map((d) => (
              <Item
                key={d}
                action={use("Use this description")}
                busy={update.isPending}
                onUse={() => apply({ meta_description: d }, "Meta description updated.")}
              >
                {d} <span className="text-muted-foreground">({d.length} characters)</span>
              </Item>
            ))}
          </ul>
        </div>
      )}
      {links.length > 0 && (
        <div className="flex flex-col gap-2">
          <h4 className="text-sm font-medium">Internal links</h4>
          <ul className="flex flex-col gap-2">
            {links.map((l) => (
              <Item
                key={l.url}
                action={use("Insert link")}
                busy={update.isPending}
                onUse={() =>
                  apply({ body: `${body.trimEnd()}\n\n${linkMarkdown(l.title, l.url)}` }, "Link added at the end of the text.")
                }
              >
                <span className="font-medium">{l.title}</span>
                <span className="block break-all text-muted-foreground">{l.url}</span>
                <span className="block text-muted-foreground">{l.reason}</span>
              </Item>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
