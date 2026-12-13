"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { Board } from "@/components/board/board";
import { CardDialog } from "@/components/board/card-dialog";
import { Presence } from "@/components/board/presence";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { useSession } from "@/lib/auth/session-store";
import { useClients } from "@/lib/queries/clients";
import type { Priority } from "@/lib/queries/strategy-items";
import {
  BOARD_LIMIT,
  useAssignees,
  useBoardTasks,
  type Assignee,
  type BoardFilters,
} from "@/lib/queries/tasks";
import type { Client } from "@/lib/queries/clients";
import { useLiveBoard } from "@/lib/realtime/use-live-board";

const PRIORITIES: Priority[] = ["p1", "p2", "p3", "p4"];

function FilterFields({
  filters,
  clients,
  assignees,
  onChange,
}: {
  filters: BoardFilters;
  clients: Client[];
  assignees: Assignee[];
  onChange: (key: keyof BoardFilters, value: string) => void;
}) {
  return (
    <>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="filter-client">Client</Label>
        <Select
          id="filter-client"
          value={filters.client_id ?? ""}
          onChange={(e) => onChange("client_id", e.target.value)}
        >
          <option value="">All clients</option>
          {clients.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </Select>
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="filter-assignee">Assignee</Label>
        <Select
          id="filter-assignee"
          value={filters.assignee_id ?? ""}
          onChange={(e) => onChange("assignee_id", e.target.value)}
        >
          <option value="">Anyone</option>
          {assignees.map((a) => (
            <option key={a.user_id} value={a.user_id}>
              {a.email}
            </option>
          ))}
        </Select>
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="filter-priority">Priority</Label>
        <Select
          id="filter-priority"
          value={filters.priority ?? ""}
          onChange={(e) => onChange("priority", e.target.value)}
        >
          <option value="">Any priority</option>
          {PRIORITIES.map((p) => (
            <option key={p} value={p}>
              {p.toUpperCase()}
            </option>
          ))}
        </Select>
      </div>
    </>
  );
}

export function BoardPage() {
  const role = useSession((s) => s.me?.role);
  const email = useSession((s) => s.me?.email);
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [adding, setAdding] = useState(false);

  // The filters live in the address, so a filtered board can be shared and survives a reload.
  const filters: BoardFilters = {
    client_id: params.get("client_id") ?? undefined,
    assignee_id: params.get("assignee_id") ?? undefined,
    priority: (PRIORITIES as string[]).includes(params.get("priority") ?? "")
      ? (params.get("priority") as Priority)
      : undefined,
  };
  const tasks = useBoardTasks(filters);
  const clients = useClients(100);
  const assignees = useAssignees();
  const live = useLiveBoard(filters.client_id ?? "board");

  if (!role) return null;
  const canPlan = role === "admin" || role === "manager";

  const cardId = params.get("card");

  function setFilter(key: keyof BoardFilters | "card", value: string) {
    const next = new URLSearchParams(params.toString());
    if (value) next.set(key, value);
    else next.delete(key);
    const query = next.toString();
    router.replace(query ? `${pathname}?${query}` : pathname);
  }

  const clientList = clients.data?.items ?? [];
  const people = assignees.data ?? [];
  const fields = (
    <FilterFields filters={filters} clients={clientList} assignees={people} onChange={setFilter} />
  );
  const filtered = Object.values(filters).some(Boolean);

  return (
    <div className="flex flex-col gap-8">
      <header className="flex flex-col gap-6 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="mb-4 font-mono text-[11px] uppercase tracking-[0.18em] text-muted-foreground">
            Workspace
          </p>
          <h1 className="font-heading text-4xl font-semibold leading-tight tracking-tight">
            Board
          </h1>
          <p className="mt-3 max-w-2xl text-sm leading-6 text-muted-foreground">
            The team&apos;s work across clients. Drag a card by its grip, or change its status in the
            card.
          </p>
        </div>
        <div className="flex flex-col gap-3 sm:items-end">
          <Presence status={live.status} users={live.users} selfName={email?.split("@")[0]} />
          {canPlan && (
            <Button className="w-fit cursor-pointer" onClick={() => setAdding(true)}>
              New card
            </Button>
          )}
        </div>
      </header>

      <div className="hidden items-end gap-4 sm:grid sm:grid-cols-3 lg:max-w-3xl">{fields}</div>
      <div className="flex items-center gap-3 sm:hidden">
        <Button variant="outline" className="cursor-pointer" onClick={() => setFiltersOpen(true)}>
          Filters{filtered ? " (on)" : ""}
        </Button>
      </div>
      <Sheet open={filtersOpen} onOpenChange={setFiltersOpen}>
        <SheetContent side="bottom" className="p-4">
          <SheetHeader>
            <SheetTitle>Filter the board</SheetTitle>
          </SheetHeader>
          <div className="flex flex-col gap-4">{fields}</div>
        </SheetContent>
      </Sheet>

      {tasks.isLoading || clients.isLoading ? (
        <Skeleton data-testid="board-skeleton" className="h-64 w-full" />
      ) : tasks.isError ? (
        <p className="text-sm text-muted-foreground">Couldn&apos;t load the board.</p>
      ) : (
        <>
          {tasks.data?.more && (
            <p role="status" className="text-sm text-muted-foreground">
              Showing the first {BOARD_LIMIT} cards. Filter by client or assignee to see the rest.
            </p>
          )}
          {tasks.data?.items.length === 0 && (
            <p className="border-y py-6 text-sm text-muted-foreground">
              {filtered
                ? "No cards match these filters."
                : canPlan
                  ? "No cards yet. Add one, or push a strategy's tasks to the board from the client's Strategy tab."
                  : "No cards yet."}
            </p>
          )}
          {/* A new `?card=` (from a notification) remounts the board so that card opens. */}
          <Board
            key={cardId ?? ""}
            initialOpenId={cardId}
            onCardClosed={() => cardId && setFilter("card", "")}
            tasks={tasks.data?.items ?? []}
            clients={clientList}
            assignees={people}
            filters={filters}
            canPlan={canPlan}
          />
        </>
      )}
      {adding && (
        <CardDialog
          task={null}
          canPlan
          clients={clientList}
          assignees={people}
          filters={filters}
          onClose={() => setAdding(false)}
        />
      )}
    </div>
  );
}
