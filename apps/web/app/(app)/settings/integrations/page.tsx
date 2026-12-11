import { IntegrationsPage } from "@/components/integrations/integrations-page";

export const metadata = { title: "Integrations · MarketPilot" };

// The session gate renders only a skeleton until the client restores the session, so the
// page is never rendered during the dev-time instant-navigation check. Opt out explicitly.
export const instant = false;

export default function Page() {
  return <IntegrationsPage />;
}
