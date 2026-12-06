import { AnalyticsPage } from "@/components/analytics/analytics-page";

export const metadata = { title: "Analytics · MarketPilot" };

// The session gate renders only a skeleton until the client restores the session, so the
// page is never rendered during the dev-time instant-navigation check. Opt out explicitly.
export const instant = false;

export default function Page() {
  return <AnalyticsPage />;
}
