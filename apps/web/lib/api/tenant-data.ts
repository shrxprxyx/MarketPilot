import { apiFetch, signOut } from "@/lib/api/client";

/** Downloads everything the agency owns as one JSON file (admin only). */
export async function downloadAgencyExport(slug: string): Promise<void> {
  const data = await apiFetch<unknown>("/tenant/export");
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = `${slug}-export.json`;
  link.click();
  URL.revokeObjectURL(url);
}

/** Permanently deletes the agency, then ends this session. The API checks the typed name. */
export async function deleteAgency(confirmName: string): Promise<void> {
  await apiFetch<void>("/tenant", {
    method: "DELETE",
    body: JSON.stringify({ confirm_name: confirmName }),
  });
  await signOut();
}
