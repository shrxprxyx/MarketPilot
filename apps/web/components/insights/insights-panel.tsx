"use client";

import { useState } from "react";
import { FormError } from "@/components/auth/auth-card";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/problem";
import { useSession } from "@/lib/auth/session-store";
import { useGenerateInsight, useInsight } from "@/lib/queries/insights";

/**
 * The AI's written insights on top of the numbers shown next to it. `path` is the insights
 * endpoint (GET reads the newest, POST generates a new one).
 */
export function InsightsPanel({ path }: { path: string }) {
  const role = useSession((s) => s.me?.role);
  const canWrite = role === "admin" || role === "manager";
  const { data, isLoading } = useInsight(path);
  const generate = useGenerateInsight(path);
  const [error, setError] = useState<string | null>(null);

  async function run() {
    setError(null);
    try {
      await generate.mutateAsync();
    } catch (e) {
      setError(e instanceof ApiError ? e.detail : "Something went wrong. Please try again.");
    }
  }

  return (
    <div className="flex flex-col gap-3 border-t pt-4">
      <div className="flex items-center justify-between gap-2">
        <h4 className="text-sm font-medium">AI insights</h4>
        {canWrite && (
          <Button
            variant="outline"
            className="cursor-pointer"
            disabled={generate.isPending}
            onClick={run}
          >
            {generate.isPending ? "Writing…" : data ? "Refresh insights" : "Generate insights"}
          </Button>
        )}
      </div>
      <FormError message={error} />
      {isLoading ? (
        <Skeleton className="h-16 w-full" />
      ) : !data ? (
        <p className="text-sm text-muted-foreground">No insights yet</p>
      ) : (
        <div className="flex flex-col gap-3">
          <p className="text-sm leading-6">{data.content.summary}</p>
          <ul className="flex flex-col gap-3">
            {data.content.insights.map((item) => (
              <li key={item.title} className="text-sm">
                <p className="font-medium">{item.title}</p>
                <p className="text-muted-foreground">{item.detail}</p>
                <p>
                  <span className="text-muted-foreground">Next step: </span>
                  {item.action}
                </p>
              </li>
            ))}
          </ul>
          <p className="text-xs text-muted-foreground">
            Written by {data.model} on{" "}
            {new Date(data.created_at).toLocaleDateString("en-US", { dateStyle: "medium" })}. The
            numbers come from your data; check the advice before acting on it.
          </p>
        </div>
      )}
    </div>
  );
}
