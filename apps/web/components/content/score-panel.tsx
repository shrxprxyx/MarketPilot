"use client";

import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api/problem";
import {
  useSeoAnalysis,
  type ContentDetail,
  type SeoCheck,
} from "@/lib/queries/content";

const LABEL = "font-mono text-[11px] uppercase tracking-[0.14em] text-muted-foreground";

const CHECK_LABEL: Record<string, string> = {
  keyword_in_title: "Keyword in the title",
  keyword_in_intro: "Keyword in the opening",
  keyword_density: "Keyword use",
  headings: "Subheadings",
  meta_description: "Meta description",
  title_length: "Title length",
  readability: "Readability",
  length: "Length",
  internal_links: "Internal links",
  keyword_in_text: "Keyword in the post",
  platform_fit: "Fits the platform",
};

type VoiceReport = {
  rules?: {
    banned_found?: { term: string; context: string }[];
    required_found?: string[];
    required_missing?: string[];
  } | null;
  judge?: { score: number; strengths?: string[]; issues?: string[] } | null;
  note?: string | null;
};

const selected = (piece: ContentDetail) =>
  piece.variations.find((v) => v.is_selected) ?? piece.variations[0];

function Score({ name, value }: { name: string; value: number | null }) {
  return (
    <p className="flex items-baseline gap-2">
      <span className={LABEL}>{name}</span>
      {value === null ? (
        <span className="text-sm text-muted-foreground">Not scored</span>
      ) : (
        <span className="font-heading text-2xl font-semibold">
          {value}
          <span className="text-sm font-normal text-muted-foreground"> / 100</span>
        </span>
      )}
    </p>
  );
}

function Reasons({ items, empty }: { items: string[]; empty?: string }) {
  if (items.length === 0) return empty ? <p className="text-sm text-muted-foreground">{empty}</p> : null;
  return (
    <ul className="list-disc pl-5 text-sm text-muted-foreground">
      {items.map((t, i) => (
        <li key={i}>{t}</li>
      ))}
    </ul>
  );
}

function Voice({ piece }: { piece: ContentDetail }) {
  const report = selected(piece)?.meta.voice as VoiceReport | undefined;
  const rules = report?.rules;
  const found = rules?.banned_found ?? [];
  const missing = rules?.required_missing ?? [];
  const kept = rules?.required_found ?? [];
  const judge = report?.judge;
  const lines = [
    ...found.map((h) => `Banned term "${h.term}" is used: …${h.context}…`),
    ...missing.map((t) => `Required term "${t}" is missing.`),
    ...kept.map((t) => `Required term "${t}" is used.`),
  ];
  return (
    <div className="flex flex-col gap-2">
      <Score name="Voice score" value={piece.voice_score} />
      {report?.note && <p className="text-sm text-muted-foreground">{report.note}</p>}
      {piece.voice_score !== null && !report && (
        <p className="text-sm text-muted-foreground">
          No breakdown was saved for this score. Edit the text to score it again.
        </p>
      )}
      {lines.length > 0 && (
        <div>
          <h4 className="text-sm font-medium">Brand rules</h4>
          <Reasons items={lines} />
        </div>
      )}
      {judge && (
        <div>
          <h4 className="text-sm font-medium">Judge: {judge.score} / 100</h4>
          <Reasons items={[...(judge.strengths ?? []), ...(judge.issues ?? []).map((i) => `To fix: ${i}`)]} />
        </div>
      )}
    </div>
  );
}

function Seo({ piece }: { piece: ContentDetail }) {
  const analyse = useSeoAnalysis(piece.id, piece.client_id);
  const checks = (selected(piece)?.meta.seo as { checks?: SeoCheck[] } | undefined)?.checks;
  return (
    <div className="flex flex-col gap-2">
      <Score name="SEO score" value={piece.seo_score} />
      {checks && checks.length > 0 ? (
        <ul className="flex flex-col gap-1 text-sm">
          {checks.map((c) => (
            <li key={c.name} className="flex flex-col">
              <span>
                <span className="font-medium">{CHECK_LABEL[c.name] ?? c.name}</span>{" "}
                <span className={c.earned < c.weight ? "text-destructive" : "text-muted-foreground"}>
                  {c.earned} / {c.weight}
                </span>
              </span>
              <span className="text-muted-foreground">{c.reason}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-muted-foreground">
          {piece.seo_score === null
            ? "This piece has not been checked yet."
            : "No breakdown was saved for this score."}{" "}
          Check SEO to see the reasons.
        </p>
      )}
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="w-fit"
        disabled={analyse.isPending}
        onClick={() =>
          analyse.mutate(undefined, {
            onError: (e) =>
              toast.error(e instanceof ApiError ? e.detail : "Something went wrong. Please try again."),
          })
        }
      >
        {analyse.isPending ? "Checking…" : "Check SEO"}
      </Button>
    </div>
  );
}

/** A score is never shown without its reasons (FR-CON-02, FR-CON-03). */
export function ScorePanel({ piece }: { piece: ContentDetail }) {
  return (
    <section aria-labelledby="scores-heading" className="flex flex-col gap-4 rounded-md border border-border p-3">
      <h3 id="scores-heading" className="text-sm font-medium">
        Scores
      </h3>
      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        <Seo piece={piece} />
        <Voice piece={piece} />
      </div>
    </section>
  );
}
