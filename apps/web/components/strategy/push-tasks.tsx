"use client";

import Link from "next/link";
import { FormError } from "@/components/auth/auth-card";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api/problem";
import { usePushTasks } from "@/lib/queries/tasks";

/** FR-STR-05: puts this version's tasks on the board. Pressing it again only adds what is missing. */
export function PushTasks({ strategyId }: { strategyId: string }) {
  const push = usePushTasks(strategyId);
  const done = push.data;
  return (
    <div className="flex flex-wrap items-center gap-3">
      <Button
        size="sm"
        variant="outline"
        className="cursor-pointer"
        disabled={push.isPending}
        onClick={() => push.mutate()}
      >
        {push.isPending ? "Pushing…" : "Push tasks to board"}
      </Button>
      <div role="status" className="text-sm text-muted-foreground">
        {done &&
          (done.created === 0
            ? "Every task is already on the board."
            : `${done.created} ${done.created === 1 ? "card" : "cards"} added to the board.`)}
        {done && (
          <>
            {" "}
            <Link href="/board" className="underline underline-offset-4 hover:text-foreground">
              Open the board
            </Link>
          </>
        )}
      </div>
      {push.isError && (
        <FormError
          message={
            push.error instanceof ApiError
              ? push.error.detail
              : "Could not push the tasks. Try again."
          }
        />
      )}
    </div>
  );
}
