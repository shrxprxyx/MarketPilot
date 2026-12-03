"use client";

import { useState } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api/problem";
import {
  useCreateVariations,
  useRecordResults,
  useSelectWinner,
  type ContentDetail,
  type ContentVariation,
} from "@/lib/queries/content";

const MAX_VARIATIONS = 5;
const detail = (e: unknown) =>
  e instanceof ApiError ? e.detail : "Something went wrong. Please try again.";

function Results({ piece, variation }: { piece: ContentDetail; variation: ContentVariation }) {
  const record = useRecordResults(piece.id, piece.client_id);
  const saved = variation.result_notes ?? "";
  const [notes, setNotes] = useState(saved);
  const id = `results-${variation.label}`;
  return (
    <form
      className="flex flex-col gap-2"
      onSubmit={async (e) => {
        e.preventDefault();
        try {
          await record.mutateAsync({ label: variation.label, result_notes: notes.trim() || null });
          toast.success(`Results for ${variation.label} saved.`);
        } catch (err) {
          toast.error(detail(err));
        }
      }}
    >
      <Label htmlFor={id}>Results for {variation.label}</Label>
      <Textarea
        id={id}
        value={notes}
        maxLength={2000}
        rows={2}
        placeholder="Clicks, replies, what you noticed"
        onChange={(e) => setNotes(e.target.value)}
      />
      <Button type="submit" variant="outline" size="sm" className="w-fit" disabled={record.isPending || notes.trim() === saved}>
        Save results
      </Button>
    </form>
  );
}

function Card({
  piece,
  variation,
  canEdit,
  canRecord,
}: {
  piece: ContentDetail;
  variation: ContentVariation;
  canEdit: boolean;
  canRecord: boolean;
}) {
  const select = useSelectWinner(piece.id, piece.client_id);
  const meta = variation.meta;
  const angle = typeof meta.angle === "string" ? meta.angle : null;
  const title = typeof meta.title === "string" ? meta.title : null;
  const warnings = Array.isArray(meta.warnings) ? (meta.warnings as string[]) : [];
  return (
    <li className="flex min-w-0 flex-col gap-3 rounded-md border border-border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <h4 className="font-heading text-base font-semibold">Variation {variation.label}</h4>
        {variation.is_selected && <Badge>Current text</Badge>}
        {angle && <span className="text-xs text-muted-foreground">Differs in its {angle}</span>}
      </div>
      {title && <p className="text-sm font-medium">{title}</p>}
      {/* Focusable so the scrolling text can be read with the keyboard alone. */}
      <div
        role="region"
        aria-label={`Wording of variation ${variation.label}`}
        tabIndex={0}
        className="max-h-64 overflow-auto whitespace-pre-wrap break-words text-sm"
      >
        {variation.body}
      </div>
      {warnings.length > 0 && (
        <ul className="list-disc pl-5 text-xs text-muted-foreground">
          {warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}
      {!variation.is_selected && (
        <p className="text-xs text-muted-foreground">Scored when it becomes the current text.</p>
      )}
      {canEdit && !variation.is_selected && (
        <div className="flex flex-col gap-1">
          <Button
            type="button"
            size="sm"
            className="w-fit"
            disabled={select.isPending}
            onClick={() =>
              select.mutate(variation.label, {
                onSuccess: () => toast.success(`Variation ${variation.label} is now the current text.`),
                onError: (e) => toast.error(detail(e)),
              })
            }
          >
            Mark winner
          </Button>
          {piece.status === "approved" && (
            <p className="text-xs text-muted-foreground">This sends the approved piece back to review.</p>
          )}
        </div>
      )}
      {canRecord ? (
        <Results piece={piece} variation={variation} />
      ) : (
        variation.result_notes && <p className="text-sm text-muted-foreground">Results: {variation.result_notes}</p>
      )}
    </li>
  );
}

function AddMore({ piece, free }: { piece: ContentDetail; free: number }) {
  const create = useCreateVariations(piece.id, piece.client_id);
  const [count, setCount] = useState(1);
  const [note, setNote] = useState<string | null>(null);
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-end gap-2">
        <div className="flex flex-col gap-1">
          <Label htmlFor="variation-count">How many more</Label>
          <select
            id="variation-count"
            className="h-9 rounded-md border border-input bg-background px-2 text-sm"
            value={Math.min(count, free)}
            onChange={(e) => setCount(Number(e.target.value))}
          >
            {Array.from({ length: free }, (_, i) => i + 1).map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
        </div>
        <Button
          type="button"
          variant="outline"
          disabled={create.isPending}
          onClick={() => {
            setNote(null);
            create.mutate(Math.min(count, free), {
              onSuccess: (r) => setNote(r.note),
              onError: (e) => toast.error(detail(e)),
            });
          }}
        >
          {create.isPending ? "Writing…" : "Write variations"}
        </Button>
      </div>
      {create.isPending && (
        <p role="status" className="text-sm text-muted-foreground">
          Writing {count} more version(s). This can take a minute.
        </p>
      )}
      {note && <p role="status" className="text-sm text-muted-foreground">{note}</p>}
    </div>
  );
}

/** Versions A to E side by side, one of them the winner (FR-CON-04). */
export function VariationsPanel({
  piece,
  canEdit,
  canRecord,
}: {
  piece: ContentDetail;
  canEdit: boolean;
  canRecord: boolean;
}) {
  const free = MAX_VARIATIONS - piece.variations.length;
  return (
    <section aria-labelledby="variations-heading" className="flex flex-col gap-3">
      <h3 id="variations-heading" className="text-sm font-medium">
        Variations
      </h3>
      <ul className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {piece.variations.map((v) => (
          <Card key={v.id} piece={piece} variation={v} canEdit={canEdit} canRecord={canRecord} />
        ))}
      </ul>
      {canEdit && free > 0 && <AddMore piece={piece} free={free} />}
    </section>
  );
}
