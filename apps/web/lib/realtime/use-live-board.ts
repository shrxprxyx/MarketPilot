"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { BOARD_MUTATION, type BoardData, type BoardFilters } from "@/lib/queries/tasks";
import { mergeCard, removeCard } from "@/lib/realtime/merge";
import { watchBoard, type BoardEvent, type LiveStatus, type PresenceUser } from "@/lib/realtime/socket";

/** With no socket, the board reads itself this often instead. */
export const FALLBACK_REFETCH_MS = 30_000;

/**
 * Keeps the board's cached views current from other windows' changes (FR-COL-03), and says who
 * else is here. Writes still go through the API; this only listens. `viewing` is the client the
 * page is filtered to, or "board" for all of them.
 */
export function useLiveBoard(viewing: string): { status: LiveStatus; users: PresenceUser[] } {
  const qc = useQueryClient();
  const [status, setStatus] = useState<LiveStatus>("connecting");
  const [users, setUsers] = useState<PresenceUser[]>([]);
  const watcher = useRef<ReturnType<typeof watchBoard> | null>(null);

  useEffect(() => {
    function apply(event: BoardEvent) {
      if (event.type === "presence") return setUsers(event.users);
      if (event.type === "comment.created") {
        return void qc.invalidateQueries({ queryKey: ["comments", event.task_id] });
      }
      // The user's own move is shown at once and settles by itself when the API answers; an
      // event in between would only be stale, and that settling reads the board again.
      if (qc.isMutating({ mutationKey: BOARD_MUTATION }) > 0) return;
      // A read that started before this change would land after it and put the old card back.
      // The change is shown now, and the read starts again so it also sees the change.
      const reading = qc.isFetching({ queryKey: ["board"] }) > 0;
      for (const [key] of qc.getQueriesData<BoardData>({ queryKey: ["board"] })) {
        const filters = key[1];
        if (typeof filters !== "object" || filters === null) continue; // the assignee list
        qc.setQueryData<BoardData>(key, (data) => {
          if (!data) return data;
          return event.type === "task.deleted"
            ? removeCard(data, event.id)
            : mergeCard(data, event.task, filters as BoardFilters);
        });
      }
      if (reading) void qc.invalidateQueries({ queryKey: ["board"] });
    }

    const live = watchBoard({
      onEvent: apply,
      onStatus: setStatus,
      onResync: () => void qc.invalidateQueries({ queryKey: ["board"] }),
    });
    watcher.current = live;
    return () => {
      live.stop();
      watcher.current = null;
    };
  }, [qc]);

  useEffect(() => {
    watcher.current?.setViewing(viewing);
  }, [viewing]);

  useEffect(() => {
    if (status !== "off") return;
    const timer = setInterval(
      () => void qc.invalidateQueries({ queryKey: ["board"] }),
      FALLBACK_REFETCH_MS,
    );
    return () => clearInterval(timer);
  }, [status, qc]);

  return { status, users };
}
