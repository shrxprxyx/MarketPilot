"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { useSession } from "@/lib/auth/session-store";
import { useAuditLog, type AuditEntry, type AuditFilters } from "@/lib/queries/audit-log";
import { useMembers } from "@/lib/queries/members";

const NO_FILTERS: AuditFilters = { action: "", entity: "" };

// One short line of what the entry recorded, e.g. "email: a@b.co, role: manager".
const detail = (meta: AuditEntry["meta"]) =>
  meta
    ? Object.entries(meta)
        .map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`)
        .join(", ")
    : "";

export function AuditLogPage() {
  const me = useSession((s) => s.me);
  const isAdmin = me?.role === "admin";
  const [draft, setDraft] = useState<AuditFilters>(NO_FILTERS);
  const [filters, setFilters] = useState<AuditFilters>(NO_FILTERS);
  // Admin-only on the API; `enabled` keeps other roles from sending the requests.
  const log = useAuditLog(filters, isAdmin);
  const members = useMembers(isAdmin);

  if (!me) return null;

  const emailOf = new Map((members.data ?? []).map((m) => [m.user_id, m.email]));
  const who = (id: string | null) =>
    id === null ? "System" : (emailOf.get(id) ?? "Former member");
  const entries = log.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <div className="flex max-w-4xl flex-col gap-10">
      <header>
        <p className="mb-4 font-mono text-[11px] uppercase tracking-[0.18em] text-muted-foreground">
          Settings
        </p>
        <h1 className="font-heading text-4xl font-semibold leading-tight tracking-tight">
          Audit log
        </h1>
        <p className="mt-3 text-sm leading-6 text-muted-foreground">
          Security-relevant actions in this agency, newest first. Entries cannot be edited or
          deleted.
        </p>
      </header>

      {!isAdmin ? (
        <p className="border-y py-10 text-sm text-muted-foreground">
          Only admins can read the audit log.
        </p>
      ) : (
        <>
          <form
            className="flex flex-wrap items-end gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              setFilters({ action: draft.action.trim(), entity: draft.entity.trim() });
            }}
          >
            <div className="flex flex-col gap-2">
              <Label htmlFor="audit-action">Action</Label>
              <Input
                id="audit-action"
                placeholder="e.g. client.created"
                value={draft.action}
                onChange={(e) => setDraft({ ...draft, action: e.target.value })}
              />
            </div>
            <div className="flex flex-col gap-2">
              <Label htmlFor="audit-entity">Entity</Label>
              <Input
                id="audit-entity"
                placeholder="e.g. client"
                value={draft.entity}
                onChange={(e) => setDraft({ ...draft, entity: e.target.value })}
              />
            </div>
            <Button type="submit" className="h-10 px-4">
              Filter
            </Button>
            {(filters.action || filters.entity) && (
              <Button
                type="button"
                variant="outline"
                className="h-10 px-4"
                onClick={() => {
                  setDraft(NO_FILTERS);
                  setFilters(NO_FILTERS);
                }}
              >
                Clear
              </Button>
            )}
          </form>

          {log.isLoading ? (
            <Skeleton data-testid="audit-skeleton" className="h-40 w-full" />
          ) : log.isError ? (
            <p role="alert" className="text-sm text-destructive">
              Could not load the audit log.
            </p>
          ) : entries.length === 0 ? (
            <p className="border-y py-10 text-sm text-muted-foreground">No entries found.</p>
          ) : (
            <>
              <ul className="divide-y border-y">
                {entries.map((e) => (
                  <li key={e.id} className="flex flex-col gap-1 py-3 text-sm">
                    <div className="flex flex-wrap items-baseline gap-x-3">
                      <span className="font-mono">{e.action}</span>
                      <span className="text-muted-foreground">{who(e.actor_id)}</span>
                      <time dateTime={e.created_at} className="text-muted-foreground">
                        {new Date(e.created_at).toLocaleString()}
                      </time>
                    </div>
                    {(detail(e.meta) || e.ip) && (
                      <p className="break-words text-xs text-muted-foreground">
                        {[detail(e.meta), e.ip && `from ${e.ip}`].filter(Boolean).join(" · ")}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
              {log.hasNextPage && (
                <Button
                  variant="outline"
                  className="w-fit"
                  disabled={log.isFetchingNextPage}
                  onClick={() => log.fetchNextPage()}
                >
                  {log.isFetchingNextPage ? "Loading…" : "Load more"}
                </Button>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}
