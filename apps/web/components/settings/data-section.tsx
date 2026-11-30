"use client";

import { useState } from "react";
import { toast } from "sonner";
import { Field, FormError } from "@/components/auth/auth-card";
import { Button } from "@/components/ui/button";
import { ApiError, GENERIC_DETAIL } from "@/lib/api/problem";
import { deleteAgency, downloadAgencyExport } from "@/lib/api/tenant-data";
import type { TenantDetail } from "@/lib/queries/tenant";

const LABEL = "font-mono text-[11px] uppercase tracking-[0.14em] text-muted-foreground";

/** Data export and agency deletion (admin only; the page only renders this for admins). */
export function DataSection({ tenant }: { tenant: TenantDetail }) {
  const [exporting, setExporting] = useState(false);
  const [confirm, setConfirm] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function exportData() {
    setExporting(true);
    try {
      await downloadAgencyExport(tenant.slug);
    } catch (e) {
      toast.error(e instanceof ApiError ? e.detail : GENERIC_DETAIL);
    } finally {
      setExporting(false);
    }
  }

  async function remove() {
    setError(null);
    setDeleting(true);
    try {
      await deleteAgency(confirm); // ends the session; the app shell then sends them to /login
    } catch (e) {
      setError(e instanceof ApiError ? e.detail : GENERIC_DETAIL);
      setDeleting(false);
    }
  }

  return (
    <>
      <section className="flex flex-col gap-6">
        <div>
          <p className={LABEL}>Export your data</p>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-muted-foreground">
            Download everything this agency owns as one JSON file: clients, audits, strategies,
            knowledge documents, usage and the activity log. Saved API keys and Google tokens are
            never included.
          </p>
        </div>
        <div>
          <Button
            type="button"
            size="lg"
            className="h-11 cursor-pointer px-6"
            disabled={exporting}
            onClick={exportData}
          >
            {exporting ? "Preparing…" : "Download export"}
          </Button>
        </div>
      </section>

      <section className="flex flex-col gap-6">
        <div>
          <p className={LABEL}>Delete agency</p>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-muted-foreground">
            Permanently deletes this agency and all its data. Team members who belong to no other
            agency lose their accounts. This cannot be undone, so export first.
          </p>
        </div>
        <div className="flex max-w-md flex-col gap-4">
          <Field
            id="confirm-delete"
            label={`Type "${tenant.name}" to confirm`}
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
            autoComplete="off"
          />
          <FormError message={error} />
          <div>
            <Button
              type="button"
              variant="destructive"
              size="lg"
              className="h-11 cursor-pointer px-6"
              disabled={confirm !== tenant.name || deleting}
              onClick={remove}
            >
              {deleting ? "Deleting…" : "Delete agency"}
            </Button>
          </div>
        </div>
      </section>
    </>
  );
}
