"use client";

import { GoogleCard, IntegrationCard } from "@/components/integrations/integration-card";
import { Skeleton } from "@/components/ui/skeleton";
import { useSession } from "@/lib/auth/session-store";
import { PROVIDERS } from "@/lib/integrations";
import { useIntegrations } from "@/lib/queries/integrations";

export function IntegrationsPage() {
  const role = useSession((s) => s.me?.role);
  const allowed = role === "admin" || role === "manager";
  const { data, isLoading, isError } = useIntegrations(allowed);

  if (!role) return null;

  const byProvider = new Map((data ?? []).map((c) => [c.provider, c]));

  return (
    <div className="flex max-w-5xl flex-col gap-12">
      <header>
        <p className="mb-4 font-mono text-[11px] uppercase tracking-[0.18em] text-muted-foreground">
          Settings
        </p>
        <h1 className="font-heading text-4xl font-semibold leading-tight tracking-tight">
          Integrations
        </h1>
        <p className="mt-3 max-w-2xl text-sm leading-6 text-muted-foreground">
          Connect the accounts MarketPilot works with. Credentials are encrypted and can&apos;t be
          viewed again after saving.
        </p>
      </header>
      {!allowed ? (
        <p className="border-y py-10 text-sm text-muted-foreground">
          Only admins and managers can see integrations. Ask an admin if you need a change.
        </p>
      ) : isLoading ? (
        <div className="flex flex-col gap-4">
          {[0, 1].map((i) => (
            <Skeleton key={i} data-testid="integration-skeleton" className="h-16 w-full" />
          ))}
        </div>
      ) : isError ? (
        <p className="text-sm text-muted-foreground">
          Couldn&apos;t load the integrations. Try again later.
        </p>
      ) : (
        <>
          {role === "manager" && (
            <p className="text-sm text-muted-foreground">
              Managers can test a connection. An admin connects and disconnects accounts.
            </p>
          )}
          <ul className="divide-y border-y">
            {PROVIDERS.map((info) => (
              <IntegrationCard
                key={info.provider}
                info={info}
                connection={byProvider.get(info.provider)}
                canManage={role === "admin"}
              />
            ))}
            <GoogleCard connection={byProvider.get("google")} />
          </ul>
        </>
      )}
    </div>
  );
}
