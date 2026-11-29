"use client";

import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { FormError } from "@/components/auth/auth-card";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/problem";
import { useSession } from "@/lib/auth/session-store";
import {
  useAnalytics,
  useConnectGoogle,
  useDisconnectGoogle,
  useGoogleLink,
  useGoogleProperties,
  useGoogleStatus,
  useSaveGoogleLink,
  type Analytics,
  type GoogleLink,
} from "@/lib/queries/google";

const message = (e: unknown) =>
  e instanceof ApiError ? e.detail : "Something went wrong. Please try again.";

// What Google's redirect back to the app reports (the `google` address parameter).
const RETURN_MESSAGES: Record<string, string> = {
  denied: "Google was not connected: the request was cancelled or not allowed.",
  scopes: "Google was not connected: allow access to both Analytics and Search Console.",
  failed: "Google could not be connected. Try again.",
  invalid: "That sign-in link expired. Start again.",
};

const num = (n: number) => n.toLocaleString();
const when = (iso: string) =>
  new Date(iso).toLocaleString("en-US", { dateStyle: "medium", timeStyle: "short" });

// ─── Connection ──────────────────────────────────────────────────────────────

function Connection({ clientId, isAdmin }: { clientId: string; isAdmin: boolean }) {
  const { data, isLoading } = useGoogleStatus();
  const connect = useConnectGoogle(clientId);
  const disconnect = useDisconnectGoogle();
  const [error, setError] = useState<string | null>(null);

  async function start() {
    setError(null);
    try {
      window.location.assign((await connect.mutateAsync()).url);
    } catch (e) {
      setError(message(e));
    }
  }

  async function remove() {
    setError(null);
    try {
      await disconnect.mutateAsync();
    } catch (e) {
      setError(message(e));
    }
  }

  if (isLoading || !data) return <Skeleton className="h-16 w-full" />;
  const needsReconnect = data.status === "needs_reconnect";

  return (
    <div className="flex flex-col gap-3 rounded-lg border p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="font-medium">Google connection</h3>
          <p className="text-sm text-muted-foreground">
            {!data.configured
              ? "Google isn't set up on this server."
              : !data.connected
                ? "Not connected"
                : needsReconnect
                  ? "Needs to be connected again"
                  : `Connected${data.email ? ` as ${data.email}` : ""}`}
          </p>
        </div>
        {isAdmin && data.configured && (
          <div className="flex gap-2">
            {(!data.connected || needsReconnect) && (
              <Button className="cursor-pointer" disabled={connect.isPending} onClick={start}>
                {needsReconnect ? "Reconnect Google" : "Connect Google"}
              </Button>
            )}
            {data.connected && (
              <Button
                variant="ghost"
                className="cursor-pointer text-destructive"
                disabled={disconnect.isPending}
                onClick={remove}
              >
                Disconnect
              </Button>
            )}
          </div>
        )}
      </div>
      {needsReconnect && (
        <p role="alert" className="text-sm text-amber-500">
          {data.last_error ?? "Google no longer accepts this connection."}{" "}
          {isAdmin ? "Reconnect to keep the numbers up to date." : "Ask an admin to reconnect."}
        </p>
      )}
      {!data.connected && data.configured && !isAdmin && (
        <p className="text-sm text-muted-foreground">Ask an admin to connect Google.</p>
      )}
      <FormError message={error} />
    </div>
  );
}

// ─── Choosing the property and site ──────────────────────────────────────────

function LinkPanel({ clientId, link }: { clientId: string; link: GoogleLink | undefined }) {
  const { data: props, isLoading, error } = useGoogleProperties(true);
  const save = useSaveGoogleLink(clientId);
  const [ga4, setGa4] = useState<string | null>(null);
  const [gsc, setGsc] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);

  const ga4Value = ga4 ?? link?.ga4_property ?? "";
  const gscValue = gsc ?? link?.gsc_site ?? "";

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setSaveError(null);
    const property = props?.ga4.find((p) => p.id === ga4Value);
    try {
      await save.mutateAsync({
        ga4_property: ga4Value || null,
        ga4_name: ga4Value ? (property?.name ?? link?.ga4_name ?? null) : null,
        gsc_site: gscValue || null,
      });
      setGa4(null);
      setGsc(null);
    } catch (err) {
      setSaveError(message(err));
    }
  }

  if (isLoading) return <Skeleton className="h-16 w-full" />;
  if (error || !props)
    return <p className="text-sm text-muted-foreground">{message(error)}</p>;

  // The saved choice stays selectable even if the account no longer lists it.
  const ga4Options = props.ga4.some((p) => p.id === link?.ga4_property) || !link?.ga4_property
    ? props.ga4
    : [{ id: link.ga4_property, name: link.ga4_name ?? link.ga4_property }, ...props.ga4];
  const gscOptions = props.gsc.some((s) => s.url === link?.gsc_site) || !link?.gsc_site
    ? props.gsc
    : [{ url: link.gsc_site, permission: "" }, ...props.gsc];

  return (
    <form onSubmit={submit} className="flex flex-col gap-3 rounded-lg border p-4">
      <h3 className="font-medium">This client&apos;s Google data</h3>
      <div className="flex flex-wrap gap-3">
        <label className="flex flex-col gap-1 text-sm">
          Analytics property
          <Select
            aria-label="Analytics property"
            value={ga4Value}
            onChange={(e) => setGa4(e.target.value)}
            className="h-10 w-72"
          >
            <option value="">None</option>
            {ga4Options.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </Select>
        </label>
        <label className="flex flex-col gap-1 text-sm">
          Search Console site
          <Select
            aria-label="Search Console site"
            value={gscValue}
            onChange={(e) => setGsc(e.target.value)}
            className="h-10 w-72"
          >
            <option value="">None</option>
            {gscOptions.map((s) => (
              <option key={s.url} value={s.url}>
                {s.url}
              </option>
            ))}
          </Select>
        </label>
      </div>
      {props.errors.ga4 && <p className="text-xs text-destructive">Analytics: {props.errors.ga4}</p>}
      {props.errors.gsc && (
        <p className="text-xs text-destructive">Search Console: {props.errors.gsc}</p>
      )}
      <div>
        <Button type="submit" variant="outline" className="cursor-pointer" disabled={save.isPending}>
          Save
        </Button>
      </div>
      <FormError message={saveError} />
    </form>
  );
}

// ─── The numbers ─────────────────────────────────────────────────────────────

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="text-lg font-semibold">{value}</p>
    </div>
  );
}

function Rows({ rows }: { rows: { label: string; value: string }[] }) {
  return (
    <ul className="flex flex-col gap-1 text-sm">
      {rows.map((r) => (
        <li key={r.label} className="flex justify-between gap-4">
          <span className="truncate">{r.label}</span>
          <span className="shrink-0 text-muted-foreground">{r.value}</span>
        </li>
      ))}
    </ul>
  );
}

function Source({
  title,
  error,
  hasData,
  fetchedAt,
  children,
}: {
  title: string;
  error?: string;
  hasData: boolean;
  fetchedAt: string | null;
  children: React.ReactNode;
}) {
  return (
    <section className="flex flex-col gap-4 rounded-lg border p-4">
      <h3 className="font-medium">{title}</h3>
      {error && (
        <p role="alert" className="text-sm text-amber-500">
          {error}
          {hasData && fetchedAt ? ` Showing the numbers saved on ${when(fetchedAt)}.` : ""}
        </p>
      )}
      {hasData ? children : !error && <p className="text-sm text-muted-foreground">No data yet</p>}
    </section>
  );
}

function Metrics({ data }: { data: Analytics }) {
  const { ga4, gsc } = data;
  return (
    <div className="flex flex-col gap-6">
      {(ga4 || data.errors.ga4) && (
        <Source
          title="Google Analytics · last 28 days"
          error={data.errors.ga4}
          hasData={!!ga4}
          fetchedAt={data.fetched_at}
        >
          {ga4 && (
            <>
              <div className="grid grid-cols-3 gap-4">
                <Stat label="Sessions" value={num(ga4.totals.sessions)} />
                <Stat label="Users" value={num(ga4.totals.users)} />
                <Stat label="Conversions" value={num(ga4.totals.conversions)} />
              </div>
              <div>
                <h4 className="mb-1 text-sm font-medium">Channels</h4>
                <Rows
                  rows={ga4.channels.map((c) => ({
                    label: c.channel,
                    value: `${num(c.sessions)} sessions`,
                  }))}
                />
              </div>
              <div>
                <h4 className="mb-1 text-sm font-medium">Top pages</h4>
                <Rows
                  rows={ga4.top_pages.map((p) => ({ label: p.path, value: `${num(p.views)} views` }))}
                />
              </div>
            </>
          )}
        </Source>
      )}
      {(gsc || data.errors.gsc) && (
        <Source
          title="Search Console · last 28 days"
          error={data.errors.gsc}
          hasData={!!gsc}
          fetchedAt={data.fetched_at}
        >
          {gsc && (
            <>
              <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
                <Stat label="Clicks" value={num(gsc.totals.clicks)} />
                <Stat label="Impressions" value={num(gsc.totals.impressions)} />
                <Stat label="CTR" value={`${gsc.totals.ctr}%`} />
                <Stat label="Average position" value={String(gsc.totals.position)} />
              </div>
              <div>
                <h4 className="mb-1 text-sm font-medium">Top queries</h4>
                <Rows
                  rows={gsc.queries.map((q) => ({
                    label: q.query,
                    value: `${num(q.clicks)} clicks · position ${q.position}`,
                  }))}
                />
              </div>
              <div>
                <h4 className="mb-1 text-sm font-medium">Top pages</h4>
                <Rows
                  rows={gsc.pages.map((p) => ({
                    label: p.page,
                    value: `${num(p.clicks)} clicks · position ${p.position}`,
                  }))}
                />
              </div>
            </>
          )}
        </Source>
      )}
    </div>
  );
}

// ─── Root section ────────────────────────────────────────────────────────────

export function AnalyticsSection({ clientId }: { clientId: string }) {
  const role = useSession((s) => s.me?.role);
  const isAdmin = role === "admin";
  const canWrite = isAdmin || role === "manager";
  const status = useGoogleStatus().data;
  const usable = !!status?.connected && status.status === "connected";
  const { data: link } = useGoogleLink(clientId);
  const linked = !!link && !!(link.ga4_property || link.gsc_site);
  const analytics = useAnalytics(clientId, linked);
  const returned = useSearchParams()?.get("google") ?? null;

  return (
    <section className="flex max-w-4xl flex-col gap-6">
      <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
        Connect the agency&apos;s Google account (read-only), choose this client&apos;s Analytics
        property and Search Console site, and see the last 28 days of traffic and search results.
      </p>
      {returned && RETURN_MESSAGES[returned] && <FormError message={RETURN_MESSAGES[returned]} />}
      <Connection clientId={clientId} isAdmin={isAdmin} />
      {usable && canWrite && <LinkPanel clientId={clientId} link={link} />}
      {linked &&
        (analytics.isLoading ? (
          <Skeleton className="h-32 w-full" />
        ) : analytics.error ? (
          <p className="text-sm text-muted-foreground">{message(analytics.error)}</p>
        ) : analytics.data ? (
          <Metrics data={analytics.data} />
        ) : null)}
      {!linked && usable && !canWrite && (
        <p className="text-sm text-muted-foreground">
          No Google data is linked to this client yet.
        </p>
      )}
    </section>
  );
}
