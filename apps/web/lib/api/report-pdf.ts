import { apiFetchBlob } from "@/lib/api/client";

/** Downloads a report's PDF; the API names the file. */
export async function downloadReportPdf(reportId: string): Promise<void> {
  const { blob, filename } = await apiFetchBlob(`/reports/${reportId}/pdf`);
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename ?? "report.pdf";
  link.click();
  URL.revokeObjectURL(url);
}
