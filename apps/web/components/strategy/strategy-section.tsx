"use client";

import Link from "next/link";
import { useState } from "react";
import { Field, FormError } from "@/components/auth/auth-card";
import { SpendBar } from "@/components/budget/spend-bar";
import { PushTasks } from "@/components/strategy/push-tasks";
import { StrategyCalendar } from "@/components/strategy/strategy-calendar";
import { StrategyTasks } from "@/components/strategy/strategy-tasks";
import { StrategyView } from "@/components/strategy/strategy-view";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/problem";
import { useSession } from "@/lib/auth/session-store";
import { useBudget, useEstimate } from "@/lib/queries/budget";
import { formatCost } from "@/lib/usage";
import {
  useApproveStrategy,
  useGenerateStrategy,
  useStrategies,
  type Strategy,
} from "@/lib/queries/strategies";

const STATUS_LABEL: Record<string, string> = {
  draft: "Draft",
  approved: "Approved",
  superseded: "Superseded",
};

const currentMonth = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
};

export function StrategySection({ clientId }: { clientId: string }) {
  const role = useSession((s) => s.me?.role);
  const canWrite = role === "admin" || role === "manager";
  const { data, isLoading, isError } = useStrategies(clientId);
  const generate = useGenerateStrategy(clientId);
  const approve = useApproveStrategy(clientId);
  const budget = useBudget(canWrite).data;
  const [month, setMonth] = useState(currentMonth);
  // Only a hard stop blocks; otherwise the bar warns and generation stays available.
  const blocked = !!budget?.hard_stop && budget.percent_used !== null && budget.percent_used >= 100;
  const estimate = useEstimate(clientId, month, canWrite && !blocked).data;
  const [picked, setPicked] = useState<Strategy | null>(null);
  // The estimate the user saw when they started a generation, kept with the strategy it made.
  const [quote, setQuote] = useState<{ id: string; max: string | null } | null>(null);
  const [error, setError] = useState<{ status: number; detail: string } | null>(null);
  const [cancelling, setCancelling] = useState(false);

  const items = data ?? [];
  const shown = picked ?? items[0];
  const hasMonth = items.some((s) => s.month === month);
  const approvedNow = shown
    ? items.find((s) => s.month === shown.month && s.status === "approved" && s.id !== shown.id)
    : undefined;

  async function stop() {
    setCancelling(true);
    try {
      await generate.cancel();
    } catch {
      setCancelling(false); // the job may have just finished; the run's own result shows next
    }
  }

  async function approveShown(s: Strategy) {
    setError(null);
    try {
      setPicked(await approve.mutateAsync(s.id));
    } catch (e) {
      setError(
        e instanceof ApiError
          ? { status: e.status, detail: e.detail }
          : { status: 0, detail: "Something went wrong. Please try again." },
      );
    }
  }

  async function run() {
    setError(null);
    setCancelling(false);
    try {
      const quoted = estimate ? estimate.cost_max_usd : undefined;
      const made = await generate.mutateAsync({ month });
      setPicked(made);
      setQuote(quoted === undefined ? null : { id: made.id, max: quoted });
    } catch (e) {
      setError(
        e instanceof ApiError
          ? { status: e.status, detail: e.detail }
          : { status: 0, detail: "Something went wrong. Please try again." },
      );
    }
  }

  return (
    <section className="flex max-w-4xl flex-col gap-8">
      <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
        A monthly plan written by your own AI model from this client&apos;s brand profile and
        knowledge, with the sources it used.
      </p>

      {canWrite && <SpendBar budget={budget} />}

      {canWrite && (
        <div className="flex flex-wrap items-end gap-4">
          <div className="w-44">
            <Field
              id="strategy-month"
              label="Month"
              type="month"
              value={month}
              onChange={(e) => setMonth(e.target.value)}
            />
          </div>
          <Button
            className="h-11 cursor-pointer px-4"
            disabled={generate.isPending || !month || blocked}
            onClick={run}
          >
            {generate.isPending ? "Generating…" : hasMonth ? "Regenerate" : "Generate strategy"}
          </Button>
          {generate.isPending && (
            <Button
              variant="outline"
              className="h-11 cursor-pointer px-4"
              disabled={cancelling}
              onClick={stop}
            >
              {cancelling ? "Cancelling…" : "Cancel"}
            </Button>
          )}
        </div>
      )}
      {canWrite && blocked && (
        <p className="text-sm text-muted-foreground">
          Monthly budget reached. An admin can raise it in AI models.
        </p>
      )}
      {canWrite && !blocked && estimate && (
        <p className="text-sm text-muted-foreground">
          {`${
            estimate.cost_max_usd === null
              ? "Cost unknown for this model"
              : `Estimated up to ${formatCost(estimate.cost_max_usd)}`
          } · about ${estimate.tokens_in_est.toLocaleString("en-US")} tokens in`}
        </p>
      )}
      <div role="status" className="text-sm text-muted-foreground">
        {generate.isPending &&
          (generate.progress
            ? `${generate.progress.message ?? "Working"} (${generate.progress.progress}%)`
            : "Generating your strategy. This can take up to a minute.")}
      </div>
      {error && (
        <div className="flex flex-col gap-2">
          <FormError message={error.detail} />
          {error.status === 409 && (
            <Link
              href="/settings/ai"
              className="w-fit text-sm underline underline-offset-4 hover:text-foreground"
            >
              Open AI models
            </Link>
          )}
        </div>
      )}

      {isLoading ? (
        <Skeleton data-testid="strategy-skeleton" className="h-40 w-full" />
      ) : isError ? (
        <p className="text-sm text-muted-foreground">Couldn&apos;t load strategies. Try again later.</p>
      ) : items.length === 0 ? (
        <p className="border-y py-10 text-sm text-muted-foreground">No strategies yet</p>
      ) : (
        <>
          <div className="flex flex-wrap gap-2">
            {items.map((s) => (
              <Button
                key={s.id}
                variant={shown?.id === s.id ? "default" : "outline"}
                size="sm"
                className="cursor-pointer"
                aria-pressed={shown?.id === s.id}
                onClick={() => setPicked(s)}
              >
                {s.month} · v{s.version}
              </Button>
            ))}
          </div>
          {shown && (
            <div className="flex flex-wrap items-center gap-3">
              <Badge variant={shown.status === "approved" ? "default" : "outline"}>
                {STATUS_LABEL[shown.status] ?? shown.status}
              </Badge>
              {canWrite && shown.status !== "approved" && (
                <Button
                  size="sm"
                  className="cursor-pointer"
                  disabled={approve.isPending}
                  onClick={() => approveShown(shown)}
                >
                  {approve.isPending ? "Approving…" : "Approve"}
                </Button>
              )}
              {canWrite && shown.status !== "approved" && approvedNow && (
                <span className="text-sm text-muted-foreground">
                  Approving this replaces v{approvedNow.version} as the approved plan for{" "}
                  {shown.month}.
                </span>
              )}
            </div>
          )}
          {shown && (
            <StrategyView
              strategy={shown}
              estimatedMaxUsd={quote?.id === shown.id ? quote.max : undefined}
            />
          )}
          {shown && canWrite && shown.status !== "superseded" && (
            <PushTasks strategyId={shown.id} />
          )}
          {shown && (
            <StrategyTasks
              strategyId={shown.id}
              month={shown.month}
              canEdit={canWrite && shown.status !== "superseded"}
            />
          )}
          {shown && (
            <StrategyCalendar
              strategyId={shown.id}
              clientId={clientId}
              month={shown.month}
              canEdit={canWrite && shown.status !== "superseded"}
            />
          )}
        </>
      )}
    </section>
  );
}
