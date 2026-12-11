import type { Metadata } from "next";
import { headers } from "next/headers";
import { notFound } from "next/navigation";
import { Suspense } from "react";
import { PublicReportView } from "@/components/reports/public-report";
import type { PublicReport } from "@/lib/reports-snapshot";

// This page is for a client of an agency: it must not carry this product's name, and it must not be
// indexed. The address is the only credential, so nothing here is cached.
export const metadata: Metadata = {
  title: "Monthly report",
  description: "Monthly marketing report",
  robots: { index: false, follow: false },
};

const apiUrl = () => process.env.API_URL ?? "http://localhost:8000/api/v1";

async function Report({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  // The API limits public reads per address, so it has to see the visitor's, not this server's.
  const forwarded = (await headers()).get("x-forwarded-for");
  let res: Response;
  try {
    res = await fetch(`${apiUrl()}/public/reports/${encodeURIComponent(token)}`, {
      cache: "no-store",
      headers: forwarded ? { "x-forwarded-for": forwarded } : {},
    });
  } catch {
    throw new Error("The report is unavailable right now.");
  }
  if (res.status === 404) notFound();
  if (!res.ok) throw new Error("The report is unavailable right now.");
  return <PublicReportView report={(await res.json()) as PublicReport} token={token} />;
}

export default function Page({ params }: { params: Promise<{ token: string }> }) {
  return (
    <Suspense fallback={<p role="status" className="p-6 text-sm">Loading the report…</p>}>
      <Report params={params} />
    </Suspense>
  );
}
