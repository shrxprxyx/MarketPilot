import { apiFetchText } from "@/lib/api/client";

/** Downloads a piece of content as Markdown or as a safe HTML page; the API names the file. */
export async function downloadContent(contentId: string, format: "md" | "html"): Promise<void> {
  const { text, filename } = await apiFetchText(`/content/${contentId}/export?format=${format}`);
  const type = format === "md" ? "text/markdown" : "text/html";
  const url = URL.createObjectURL(new Blob([text], { type: `${type};charset=utf-8` }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename ?? `content.${format}`;
  link.click();
  URL.revokeObjectURL(url);
}
