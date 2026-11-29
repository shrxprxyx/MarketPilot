import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AnalyticsSection } from "@/components/analytics/analytics-section";
import { ApiError } from "@/lib/api/problem";
import { useSession, type Role } from "@/lib/auth/session-store";

const status = (over = {}) => ({
  configured: true,
  connected: true,
  status: "connected",
  email: "agency@gmail.com",
  connected_at: "2026-11-29T10:00:00Z",
  last_error: null,
  ...over,
});
const emptyLink = { ga4_property: null, ga4_name: null, gsc_site: null, fetched_at: null };
const properties = {
  ga4: [{ id: "properties/123", name: "Acme site (Acme Account)" }],
  gsc: [{ url: "https://acme.test/", permission: "siteOwner" }],
  errors: {},
};
const row = { clicks: 120, impressions: 4000, ctr: 3, position: 8.5 };
const analytics = (over = {}) => ({
  ga4: {
    totals: { sessions: 1200, users: 900, conversions: 30 },
    channels: [{ channel: "Organic Search", sessions: 700 }],
    top_pages: [{ path: "/pricing", views: 500 }],
  },
  gsc: {
    totals: row,
    queries: [{ query: "solar panels", ...row }],
    pages: [{ page: "https://acme.test/", ...row }],
  },
  errors: {},
  fetched_at: "2026-11-29T10:00:00Z",
  ...over,
});

let statusState: { data?: unknown; isLoading: boolean } = { data: status(), isLoading: false };
let linkState: { data?: unknown } = { data: emptyLink };
let propsState: { data?: unknown; isLoading: boolean; error: unknown } = {
  data: properties,
  isLoading: false,
  error: null,
};
let analyticsState: { data?: unknown; isLoading: boolean; error: unknown } = {
  data: undefined,
  isLoading: false,
  error: null,
};
let search = "";
const connect = vi.fn();
const disconnect = vi.fn();
const save = vi.fn();
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(search) }));
vi.mock("@/lib/queries/google", () => ({
  useGoogleStatus: () => statusState,
  useGoogleLink: () => linkState,
  useGoogleProperties: () => propsState,
  useAnalytics: () => analyticsState,
  useConnectGoogle: () => ({ mutateAsync: (...a: unknown[]) => connect(...a), isPending: false }),
  useDisconnectGoogle: () => ({
    mutateAsync: (...a: unknown[]) => disconnect(...a),
    isPending: false,
  }),
  useSaveGoogleLink: () => ({ mutateAsync: (...a: unknown[]) => save(...a), isPending: false }),
}));

function as(role: Role) {
  useSession.getState().setSession("t", {
    user_id: "u",
    tenant_id: "t",
    role,
    email: "a@b.co",
    tenant_name: "Acme Agency",
  });
}

const assign = vi.fn();
beforeEach(() => {
  statusState = { data: status(), isLoading: false };
  linkState = { data: emptyLink };
  propsState = { data: properties, isLoading: false, error: null };
  analyticsState = { data: undefined, isLoading: false, error: null };
  search = "";
  connect.mockReset();
  disconnect.mockReset();
  save.mockReset();
  assign.mockReset();
  Object.defineProperty(window, "location", {
    configurable: true,
    value: { ...window.location, assign },
  });
  useSession.getState().clear();
});

describe("connection", () => {
  it("says when Google is not set up on the server, with nothing to click", () => {
    as("admin");
    statusState = { data: status({ configured: false, connected: false, status: null }), isLoading: false };
    render(<AnalyticsSection clientId="c1" />);
    expect(screen.getByText("Google isn't set up on this server.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Connect Google" })).not.toBeInTheDocument();
  });

  it("lets an admin connect, sending the browser to Google", async () => {
    as("admin");
    statusState = { data: status({ connected: false, status: null, email: null }), isLoading: false };
    connect.mockResolvedValue({ url: "https://accounts.google.com/o/oauth2/v2/auth?x=1" });
    render(<AnalyticsSection clientId="c1" />);
    await userEvent.click(screen.getByRole("button", { name: "Connect Google" }));
    expect(assign).toHaveBeenCalledWith("https://accounts.google.com/o/oauth2/v2/auth?x=1");
  });

  it("tells a manager to ask an admin instead of offering to connect", () => {
    as("manager");
    statusState = { data: status({ connected: false, status: null }), isLoading: false };
    render(<AnalyticsSection clientId="c1" />);
    expect(screen.getByText("Ask an admin to connect Google.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Connect Google" })).not.toBeInTheDocument();
  });

  it("shows who is connected and lets an admin disconnect", async () => {
    as("admin");
    disconnect.mockResolvedValue(undefined);
    render(<AnalyticsSection clientId="c1" />);
    expect(screen.getByText("Connected as agency@gmail.com")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Disconnect" }));
    expect(disconnect).toHaveBeenCalledTimes(1);
  });

  it("shows why starting the connection failed", async () => {
    as("admin");
    statusState = { data: status({ connected: false, status: null }), isLoading: false };
    connect.mockRejectedValue(new ApiError(409, "Conflict", "Google is not set up on this server."));
    render(<AnalyticsSection clientId="c1" />);
    await userEvent.click(screen.getByRole("button", { name: "Connect Google" }));
    expect(await screen.findByText("Google is not set up on this server.")).toBeInTheDocument();
  });

  it("asks to reconnect when Google rejected the connection, and hides the linking form", () => {
    as("admin");
    statusState = {
      data: status({ status: "needs_reconnect", last_error: "Connect Google again." }),
      isLoading: false,
    };
    render(<AnalyticsSection clientId="c1" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Connect Google again.");
    expect(screen.getByRole("button", { name: "Reconnect Google" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Analytics property")).not.toBeInTheDocument();
  });

  it("tells a manager to ask an admin to reconnect", () => {
    as("manager");
    statusState = { data: status({ status: "needs_reconnect", last_error: "x" }), isLoading: false };
    render(<AnalyticsSection clientId="c1" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Ask an admin to reconnect.");
    expect(screen.queryByRole("button", { name: "Reconnect Google" })).not.toBeInTheDocument();
  });

  it("explains what happened when Google sends the user back", () => {
    as("admin");
    search = "google=scopes";
    render(<AnalyticsSection clientId="c1" />);
    expect(screen.getByText(/allow access to both Analytics and Search Console/)).toBeInTheDocument();
  });
});

describe("linking", () => {
  it("saves the chosen property and site", async () => {
    as("manager");
    save.mockResolvedValue({});
    render(<AnalyticsSection clientId="c1" />);
    await userEvent.selectOptions(screen.getByLabelText("Analytics property"), "properties/123");
    await userEvent.selectOptions(screen.getByLabelText("Search Console site"), "https://acme.test/");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(save).toHaveBeenCalledWith({
      ga4_property: "properties/123",
      ga4_name: "Acme site (Acme Account)",
      gsc_site: "https://acme.test/",
    });
  });

  it("keeps a saved choice selectable and can clear it", async () => {
    as("manager");
    save.mockResolvedValue({});
    linkState = {
      data: { ...emptyLink, ga4_property: "properties/999", ga4_name: "Old site" },
    };
    render(<AnalyticsSection clientId="c1" />);
    expect(screen.getByLabelText("Analytics property")).toHaveValue("properties/999");
    await userEvent.selectOptions(screen.getByLabelText("Analytics property"), "");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(save).toHaveBeenCalledWith({ ga4_property: null, ga4_name: null, gsc_site: null });
  });

  it("shows why saving failed and what Google reported about each list", async () => {
    as("manager");
    propsState = {
      data: { ...properties, errors: { ga4: "Google Analytics Admin API has not been used." } },
      isLoading: false,
      error: null,
    };
    save.mockRejectedValue(new ApiError(422, "Unprocessable Entity", "Pick a valid property."));
    render(<AnalyticsSection clientId="c1" />);
    expect(screen.getByText(/Admin API has not been used/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Pick a valid property.")).toBeInTheDocument();
  });

  it("does not offer linking to a member", () => {
    as("member");
    linkState = { data: emptyLink };
    render(<AnalyticsSection clientId="c1" />);
    expect(screen.queryByLabelText("Analytics property")).not.toBeInTheDocument();
    expect(screen.getByText("No Google data is linked to this client yet.")).toBeInTheDocument();
  });
});

describe("numbers", () => {
  beforeEach(() => {
    linkState = {
      data: { ...emptyLink, ga4_property: "properties/123", gsc_site: "https://acme.test/" },
    };
  });

  it("shows Analytics and Search Console for the linked client", () => {
    as("member");
    analyticsState = { data: analytics(), isLoading: false, error: null };
    render(<AnalyticsSection clientId="c1" />);
    expect(screen.getByText("1,200")).toBeInTheDocument(); // sessions
    expect(screen.getByText("Organic Search")).toBeInTheDocument();
    expect(screen.getByText("/pricing")).toBeInTheDocument();
    expect(screen.getByText("4,000")).toBeInTheDocument(); // impressions
    expect(screen.getByText("3%")).toBeInTheDocument();
    expect(screen.getByText("solar panels")).toBeInTheDocument();
  });

  it("says the numbers are old when Google could not be reached", () => {
    as("member");
    analyticsState = {
      data: analytics({ errors: { ga4: "Google could not be reached." } }),
      isLoading: false,
      error: null,
    };
    render(<AnalyticsSection clientId="c1" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Google could not be reached.");
    expect(screen.getByRole("alert")).toHaveTextContent("Showing the numbers saved on");
    expect(screen.getByText("1,200")).toBeInTheDocument(); // the saved numbers are still there
  });

  it("shows a source's error even when it has never had data", () => {
    as("member");
    analyticsState = {
      data: analytics({ ga4: null, errors: { ga4: "Google refused the request (403)." } }),
      isLoading: false,
      error: null,
    };
    render(<AnalyticsSection clientId="c1" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Google refused the request (403).");
    expect(screen.getByRole("alert")).not.toHaveTextContent("Showing the numbers saved");
  });

  it("shows a loading state and a failure to load", () => {
    as("member");
    analyticsState = { data: undefined, isLoading: true, error: null };
    const { rerender } = render(<AnalyticsSection clientId="c1" />);
    expect(screen.queryByText("Organic Search")).not.toBeInTheDocument();
    analyticsState = {
      data: undefined,
      isLoading: false,
      error: new ApiError(409, "Conflict", "Link a Google Analytics property first."),
    };
    rerender(<AnalyticsSection clientId="c1" />);
    expect(screen.getByText("Link a Google Analytics property first.")).toBeInTheDocument();
  });
});
