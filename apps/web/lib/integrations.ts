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

// Trello's key and token and Asana's personal access token never hold spaces, so a stray one from
// copying is trimmed, as on the API side (apps/api/app/integrations/{trello,asana}.py).
export const trelloSchema = z.object({
  api_key: z
    .string()
    .trim()
    .min(1, "API key is required")
    .max(100, "API key is too long")
    .regex(/^[A-Za-z0-9_-]+$/, "The API key has only letters, digits, - and _"),
  token: z
    .string()
    .trim()
    .min(1, "Token is required")
    .max(300, "Token is too long")
    .regex(/^[A-Za-z0-9_-]+$/, "The token has only letters, digits, - and _"),
});

export const asanaSchema = z.object({
  personal_access_token: z
    .string()
    .trim()
    .min(1, "Personal access token is required")
    .max(300, "Personal access token is too long")
    .regex(/^[A-Za-z0-9/:_.-]+$/, "That doesn't look like a personal access token"),
});

export type ProviderField = {
  name: string;
  label: string;
  type?: "password";
  placeholder?: string;
};

export type ProviderInfo = {
  provider: "wordpress" | "trello" | "asana";
  name: string;
  blurb: string;
  help: string;
  /** What stops when it is disconnected, finishing "The saved credentials are deleted. ...". */
  stops: string;
  fields: ProviderField[];
  schema: z.ZodType<Record<string, string>, Record<string, string>>;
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
    stops: "Publishing to WordPress stops until you connect it again. Content already published stays where it is.",
    fields: [
      { name: "site_url", label: "Site address", placeholder: "https://example.com" },
      { name: "username", label: "Username" },
      { name: "application_password", label: "Application password", type: "password" },
    ],
    schema: wordpressSchema,
  },
  {
    provider: "trello",
    name: "Trello",
    blurb: "Send Kanban cards to a Trello list.",
    help:
      "In Trello, open trello.com/power-ups/admin, create a Power-Up, copy its API key, then choose " +
      "Generate a token and copy that too. Both are encrypted when saved and can't be shown again.",
    stops: "Sending cards to Trello stops until you connect it again. Cards already sent stay where they are.",
    fields: [
      { name: "api_key", label: "API key" },
      { name: "token", label: "Token", type: "password" },
    ],
    schema: trelloSchema,
  },
  {
    provider: "asana",
    name: "Asana",
    blurb: "Send Kanban cards to an Asana project.",
    help:
      "In Asana, open My settings, then Apps, then Manage Developer Apps, and create a personal " +
      "access token. Paste it here. It is encrypted when saved and can't be shown again.",
    stops: "Sending cards to Asana stops until you connect it again. Tasks already sent stay where they are.",
    fields: [{ name: "personal_access_token", label: "Personal access token", type: "password" }],
    schema: asanaSchema,
  },
];
