"use client";

import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";
import { ConnectDialog } from "@/components/integrations/connect-dialog";
import { FormError } from "@/components/auth/auth-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ApiError } from "@/lib/api/problem";
import type { Integration, ProviderInfo } from "@/lib/integrations";
import { useDisconnectIntegration, useTestIntegration } from "@/lib/queries/integrations";

const detailOf = (e: unknown) =>
  e instanceof ApiError ? e.detail : "Something went wrong. Please try again.";

function StatusBadge({ connection }: { connection: Integration | undefined }) {
  if (!connection) return <Badge variant="outline">Not connected</Badge>;
  return connection.status === "connected" ? (
    <Badge variant="outline">Connected</Badge>
  ) : (
    <Badge variant="destructive">Needs reconnecting</Badge>
  );
}

function Shell({
  name,
  connection,
  blurb,
  children,
}: {
  name: string;
  connection: Integration | undefined;
  blurb: string;
  children?: React.ReactNode;
}) {
  return (
    <li aria-label={name} className="flex flex-wrap items-start justify-between gap-3 py-5">
      <div className="min-w-0">
        <div className="flex items-center gap-3">
          <h3 className="font-medium">{name}</h3>
          <StatusBadge connection={connection} />
        </div>
        <p className="mt-1 text-sm text-muted-foreground">
          {connection ? (connection.label ?? "") : blurb}
        </p>
        {connection?.last_error && (
          <p className="mt-1 text-sm text-destructive">Last check: {connection.last_error}</p>
        )}
      </div>
      {children}
    </li>
  );
}

/** Google is connected from a client's Analytics tab, where the property is chosen; the card only
 * shows where it stands. */
export function GoogleCard({ connection }: { connection: Integration | undefined }) {
  return (
    <Shell
      name="Google"
      connection={connection}
      blurb="Analytics and Search Console numbers for reports."
    >
      <p className="max-w-xs text-sm text-muted-foreground">
        Connect or change Google from the Analytics tab of{" "}
        <Link href="/clients" className="underline underline-offset-4">
          a client
        </Link>
        .
      </p>
    </Shell>
  );
}

export function IntegrationCard({
  info,
  connection,
  canManage,
}: {
  info: ProviderInfo;
  connection: Integration | undefined;
  /** Admins connect and disconnect; managers can only test. */
  canManage: boolean;
}) {
  const test = useTestIntegration();
  const disconnect = useDisconnectIntegration();
  const [connecting, setConnecting] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function runTest() {
    setError(null);
    try {
      const result = await test.mutateAsync(info.provider);
      if (result.status === "connected") toast.success(`${info.name} is working`);
      else toast.error(result.last_error ?? `${info.name} needs to be connected again`);
    } catch (e) {
      setError(detailOf(e));
    }
  }

  async function confirmDisconnect() {
    setError(null);
    try {
      await disconnect.mutateAsync(info.provider);
      toast.success(`${info.name} disconnected`);
      setConfirming(false);
    } catch (e) {
      setError(detailOf(e));
      setConfirming(false);
    }
  }

  return (
    <Shell name={info.name} connection={connection} blurb={info.blurb}>
      <div className="flex flex-wrap gap-2">
        {connection && (
          <Button
            variant="outline"
            aria-label={`Test ${info.name}`}
            disabled={test.isPending}
            onClick={runTest}
          >
            {test.isPending ? "Testing…" : "Test"}
          </Button>
        )}
        {canManage && (
          <Button
            variant={connection?.status === "needs_reconnect" ? "default" : "outline"}
            aria-label={`${connection ? "Reconnect" : "Connect"} ${info.name}`}
            onClick={() => setConnecting(true)}
          >
            {connection ? "Reconnect" : "Connect"}
          </Button>
        )}
        {canManage && connection && (
          <Button
            variant="outline"
            aria-label={`Disconnect ${info.name}`}
            onClick={() => setConfirming(true)}
          >
            Disconnect
          </Button>
        )}
      </div>
      {error && (
        <div className="basis-full">
          <FormError message={error} />
        </div>
      )}
      <ConnectDialog info={info} open={connecting} onOpenChange={setConnecting} />
      <Dialog open={confirming} onOpenChange={setConfirming}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Disconnect {info.name}?</DialogTitle>
            <DialogDescription>
              The saved credentials are deleted. Publishing to {info.name} stops until you connect it
              again. Content already published stays where it is.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirming(false)}>
              Cancel
            </Button>
            <Button variant="destructive" disabled={disconnect.isPending} onClick={confirmDisconnect}>
              Disconnect {info.name}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Shell>
  );
}
