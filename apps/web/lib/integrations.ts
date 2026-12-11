import { z } from "zod";

export type IntegrationStatus = "connected" | "needs_reconnect";

/** One row of GET /integrations: never a credential, only what the card shows. */
export type Integration = {
  provider: string;
  status: IntegrationStatus;
  label: string | null;
  last_error: string | null;
  connected_at: string;
};

// Mirrors the API's rules (apps/api/app/integrations/wordpress.py); the API has the last word.
// The password is never trimmed: a space could be part of it.
export const wordpressSchema = z.object({
  site_url: z
    .string()
    .trim()
    .min(1, "Site address is required")
    .max(500, "Site address is too long")
    // Only a web address is checked here. Whether plain http is allowed depends on the setup
    // (a local one allows it), so the API decides and says so.
    .regex(/^https?:\/\//i, "Enter the site's web address, such as https://example.com"),
  username: z.string().trim().min(1, "Username is required").max(200, "Username is too long"),
  application_password: z
    .string()
    .min(1, "Application password is required")
    .max(200, "Application password is too long"),
});
export type WordPressValues = z.infer<typeof wordpressSchema>;

export type ProviderField = {
  name: keyof WordPressValues;
  label: string;
  type?: "password";
  placeholder?: string;
};

export type ProviderInfo = {
  provider: "wordpress";
  name: string;
  blurb: string;
  help: string;
  fields: ProviderField[];
};

/** The providers this page connects itself. Google is connected from a client's page. */
export const PROVIDERS: ProviderInfo[] = [
  {
    provider: "wordpress",
    name: "WordPress",
    blurb: "Publish approved blog posts to your site as drafts or live posts.",
    help:
      "In WordPress, open Users, then your profile, then Application Passwords. Add one for this " +
      "app and paste it here. It is encrypted when saved and can't be shown again.",
    fields: [
      { name: "site_url", label: "Site address", placeholder: "https://example.com" },
      { name: "username", label: "Username" },
      { name: "application_password", label: "Application password", type: "password" },
    ],
  },
];
