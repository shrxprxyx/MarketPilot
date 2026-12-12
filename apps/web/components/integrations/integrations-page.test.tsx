import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IntegrationsPage } from "@/components/integrations/integrations-page";
import { ApiError } from "@/lib/api/problem";
import type { Integration } from "@/lib/integrations";

let role: "admin" | "manager" | "member" | undefined = "admin";
let list: { data?: Integration[]; isLoading: boolean; isError: boolean } = {
  data: [], isLoading: false, isError: false,
};
const connect = vi.fn();
const test = vi.fn();
const disconnect = vi.fn();
const toast = { success: vi.fn(), error: vi.fn() };
let enabledWith: boolean | undefined;

vi.mock("sonner", () => ({ toast: { success: (m: string) => toast.success(m), error: (m: string) => toast.error(m) } }));
vi.mock("@/lib/auth/session-store", () => ({
  useSession: (select: (s: { me?: { role?: string } }) => unknown) => select({ me: role ? { role } : undefined }),
}));
vi.mock("@/lib/queries/integrations", () => ({
  useIntegrations: (enabled: boolean) => {
    enabledWith = enabled;
    return list;
  },
  useConnectIntegration: () => ({ mutateAsync: (...a: unknown[]) => connect(...a) }),
  useTestIntegration: () => ({ mutateAsync: (...a: unknown[]) => test(...a), isPending: false }),
  useDisconnectIntegration: () => ({ mutateAsync: (...a: unknown[]) => disconnect(...a), isPending: false }),
}));

const wp = (over: Partial<Integration> = {}): Integration => ({
  provider: "wordpress", status: "connected", label: "blog.example.com", last_error: null,
  connected_at: "2026-12-01T10:00:00Z", ...over,
});
const card = (name: string) => screen.getByRole("listitem", { name });

beforeEach(() => {
  role = "admin";
  list = { data: [], isLoading: false, isError: false };
  [connect, test, disconnect, toast.success, toast.error].forEach((m) => m.mockReset());
  enabledWith = undefined;
});

describe("the page", () => {
  it("shows WordPress as not connected, with Connect, and Google as read-only", () => {
    render(<IntegrationsPage />);
    expect(screen.getByRole("heading", { name: "Integrations" })).toBeInTheDocument();
    const wordpress = card("WordPress");
    expect(within(wordpress).getByText("Not connected")).toBeInTheDocument();
    expect(within(wordpress).getByRole("button", { name: "Connect WordPress" })).toBeInTheDocument();
    expect(within(wordpress).queryByRole("button", { name: /Test|Disconnect/ })).not.toBeInTheDocument();
    const google = card("Google");
    expect(within(google).getByText("Not connected")).toBeInTheDocument();
    expect(within(google).getByRole("link", { name: "a client" })).toHaveAttribute("href", "/clients");
    expect(within(google).queryByRole("button")).not.toBeInTheDocument();
  });

  it("shows a connection's label and, when it failed, why", () => {
    list = { data: [wp({ status: "needs_reconnect", last_error: "WordPress rejected the username or application password." })], isLoading: false, isError: false };
    render(<IntegrationsPage />);
    const wordpress = card("WordPress");
    expect(within(wordpress).getByText("Needs reconnecting")).toBeInTheDocument();
    expect(within(wordpress).getByText("blog.example.com")).toBeInTheDocument();
    expect(within(wordpress).getByText(/Last check: WordPress rejected the username/)).toBeInTheDocument();
    expect(within(wordpress).getByRole("button", { name: "Reconnect WordPress" })).toBeInTheDocument();
  });

  it("lists Google's account without any action", () => {
    list = { data: [{ ...wp({ provider: "google", label: "owner@gmail.example" }) }], isLoading: false, isError: false };
    render(<IntegrationsPage />);
    expect(within(card("Google")).getByText("Connected")).toBeInTheDocument();
    expect(within(card("Google")).getByText("owner@gmail.example")).toBeInTheDocument();
  });

  it("shows skeletons, an error, and nothing before the session is known", () => {
    list = { isLoading: true, isError: false };
    const { rerender } = render(<IntegrationsPage />);
    expect(screen.getAllByTestId("integration-skeleton").length).toBeGreaterThan(0);
    list = { isLoading: false, isError: true };
    rerender(<IntegrationsPage />);
    expect(screen.getByText(/Couldn't load the integrations/)).toBeInTheDocument();
    role = undefined;
    const { container } = render(<IntegrationsPage />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("who sees what", () => {
  it("tells a member there is nothing for them and does not ask for the list", () => {
    role = "member";
    render(<IntegrationsPage />);
    expect(screen.getByText(/Only admins and managers can see integrations/)).toBeInTheDocument();
    expect(screen.queryByRole("listitem", { name: "WordPress" })).not.toBeInTheDocument();
    expect(enabledWith).toBe(false);
  });

  it("lets a manager test a connection but not connect, reconnect or disconnect", () => {
    role = "manager";
    list = { data: [wp()], isLoading: false, isError: false };
    render(<IntegrationsPage />);
    const wordpress = card("WordPress");
    expect(within(wordpress).getByRole("button", { name: "Test WordPress" })).toBeInTheDocument();
    expect(within(wordpress).queryByRole("button", { name: /Connect|Reconnect|Disconnect/ })).not.toBeInTheDocument();
    expect(screen.getByText(/Managers can test a connection/)).toBeInTheDocument();
  });
});

describe("connecting", () => {
  async function open() {
    const user = userEvent.setup();
    render(<IntegrationsPage />);
    await user.click(screen.getByRole("button", { name: "Connect WordPress" }));
    return { user, dialog: screen.getByRole("dialog") };
  }

  it("asks for the three fields, with the password hidden, and says how to get one", async () => {
    const { dialog } = await open();
    expect(within(dialog).getByLabelText("Site address")).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Username")).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Application password")).toHaveAttribute("type", "password");
    expect(within(dialog).getByText(/Application Passwords/)).toBeInTheDocument();
  });

  it("checks the form before sending anything", async () => {
    const { user, dialog } = await open();
    await user.type(within(dialog).getByLabelText("Site address"), "example.com");
    await user.click(within(dialog).getByRole("button", { name: "Connect WordPress" }));
    expect(await within(dialog).findByText(/Enter the site's web address/)).toBeInTheDocument();
    expect(within(dialog).getByText("Username is required")).toBeInTheDocument();
    expect(connect).not.toHaveBeenCalled();
  });

  it("sends the credentials once, closes, and clears the fields", async () => {
    connect.mockResolvedValue(wp());
    const { user, dialog } = await open();
    await user.type(within(dialog).getByLabelText("Site address"), "https://example.com");
    await user.type(within(dialog).getByLabelText("Username"), "editor");
    await user.type(within(dialog).getByLabelText("Application password"), "abcd efgh");
    await user.click(within(dialog).getByRole("button", { name: "Connect WordPress" }));
    await waitFor(() => expect(connect).toHaveBeenCalledTimes(1));
    expect(connect).toHaveBeenCalledWith({
      provider: "wordpress",
      credentials: { site_url: "https://example.com", username: "editor", application_password: "abcd efgh" },
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(toast.success).toHaveBeenCalledWith("WordPress connected");
    await user.click(screen.getByRole("button", { name: "Connect WordPress" }));
    expect(screen.getByLabelText("Application password")).toHaveValue(""); // never kept
  });

  it("shows why the site said no, and keeps the dialog open", async () => {
    connect.mockRejectedValue(new ApiError(422, "Unprocessable Entity", "WordPress rejected the username or application password."));
    const { user, dialog } = await open();
    await user.type(within(dialog).getByLabelText("Site address"), "https://example.com");
    await user.type(within(dialog).getByLabelText("Username"), "editor");
    await user.type(within(dialog).getByLabelText("Application password"), "wrong");
    await user.click(within(dialog).getByRole("button", { name: "Connect WordPress" }));
    expect(await within(dialog).findByText("WordPress rejected the username or application password.")).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });
});

describe("testing and disconnecting", () => {
  beforeEach(() => {
    list = { data: [wp()], isLoading: false, isError: false };
  });

  it("says when the connection works and when it does not", async () => {
    const user = userEvent.setup();
    render(<IntegrationsPage />);
    test.mockResolvedValueOnce(wp());
    await user.click(screen.getByRole("button", { name: "Test WordPress" }));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("WordPress is working"));
    expect(test).toHaveBeenCalledWith("wordpress");
    test.mockResolvedValueOnce(wp({ status: "needs_reconnect", last_error: "No WordPress REST API was found at this address." }));
    await user.click(screen.getByRole("button", { name: "Test WordPress" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("No WordPress REST API was found at this address."));
  });

  it("shows an error from the test itself", async () => {
    test.mockRejectedValue(new ApiError(429, "Too Many Requests", "Rate limit reached for this user."));
    const user = userEvent.setup();
    render(<IntegrationsPage />);
    await user.click(screen.getByRole("button", { name: "Test WordPress" }));
    expect(await screen.findByText("Rate limit reached for this user.")).toBeInTheDocument();
  });

  it("disconnects only after a confirmation that says the credentials are deleted", async () => {
    disconnect.mockResolvedValue(undefined);
    const user = userEvent.setup();
    render(<IntegrationsPage />);
    await user.click(screen.getByRole("button", { name: "Disconnect WordPress" }));
    expect(disconnect).not.toHaveBeenCalled();
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(/saved credentials are deleted/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Disconnect WordPress" }));
    await waitFor(() => expect(disconnect).toHaveBeenCalledWith("wordpress"));
    expect(toast.success).toHaveBeenCalledWith("WordPress disconnected");
  });

  it("can back out of disconnecting", async () => {
    const user = userEvent.setup();
    render(<IntegrationsPage />);
    await user.click(screen.getByRole("button", { name: "Disconnect WordPress" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
    expect(disconnect).not.toHaveBeenCalled();
  });
});

describe("Trello and Asana", () => {
  const tool = (provider: string, over: Partial<Integration> = {}): Integration => ({
    ...wp(), provider, label: "agency", ...over,
  });

  it("lists both next to WordPress, each with Connect", () => {
    render(<IntegrationsPage />);
    for (const name of ["Trello", "Asana"]) {
      expect(within(card(name)).getByText("Not connected")).toBeInTheDocument();
      expect(within(card(name)).getByRole("button", { name: `Connect ${name}` })).toBeInTheDocument();
    }
  });

  it("asks Trello for a key and a hidden token, and says where to get them", async () => {
    const user = userEvent.setup();
    render(<IntegrationsPage />);
    await user.click(screen.getByRole("button", { name: "Connect Trello" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByLabelText("API key")).not.toHaveAttribute("type", "password");
    expect(within(dialog).getByLabelText("Token")).toHaveAttribute("type", "password");
    expect(within(dialog).getByText(/power-ups\/admin/)).toBeInTheDocument();
  });

  it("connects Trello with the key and token, trimmed, and clears them", async () => {
    connect.mockResolvedValue(tool("trello"));
    const user = userEvent.setup();
    render(<IntegrationsPage />);
    await user.click(screen.getByRole("button", { name: "Connect Trello" }));
    const dialog = screen.getByRole("dialog");
    await user.type(within(dialog).getByLabelText("API key"), " k3yk3y ");
    await user.type(within(dialog).getByLabelText("Token"), "t0k3n");
    await user.click(within(dialog).getByRole("button", { name: "Connect Trello" }));
    await waitFor(() => expect(connect).toHaveBeenCalledWith({
      provider: "trello", credentials: { api_key: "k3yk3y", token: "t0k3n" },
    }));
    expect(toast.success).toHaveBeenCalledWith("Trello connected");
    await user.click(screen.getByRole("button", { name: "Connect Trello" }));
    expect(screen.getByLabelText("Token")).toHaveValue("");
  });

  it("connects Asana with its personal access token", async () => {
    connect.mockResolvedValue(tool("asana"));
    const user = userEvent.setup();
    render(<IntegrationsPage />);
    await user.click(screen.getByRole("button", { name: "Connect Asana" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByLabelText("Personal access token")).toHaveAttribute("type", "password");
    await user.type(within(dialog).getByLabelText("Personal access token"), "1/1203:abc");
    await user.click(within(dialog).getByRole("button", { name: "Connect Asana" }));
    await waitFor(() => expect(connect).toHaveBeenCalledWith({
      provider: "asana", credentials: { personal_access_token: "1/1203:abc" },
    }));
  });

  it("checks the fields before sending anything", async () => {
    const user = userEvent.setup();
    render(<IntegrationsPage />);
    await user.click(screen.getByRole("button", { name: "Connect Trello" }));
    const dialog = screen.getByRole("dialog");
    await user.type(within(dialog).getByLabelText("API key"), "a b&c");
    await user.click(within(dialog).getByRole("button", { name: "Connect Trello" }));
    expect(await within(dialog).findByText("The API key has only letters, digits, - and _")).toBeInTheDocument();
    expect(within(dialog).getByText("Token is required")).toBeInTheDocument();
    expect(connect).not.toHaveBeenCalled();
  });

  it("shows the reason when the tool refuses the credentials", async () => {
    connect.mockRejectedValue(new ApiError(422, "Unprocessable Entity", "Trello rejected the API key or token."));
    const user = userEvent.setup();
    render(<IntegrationsPage />);
    await user.click(screen.getByRole("button", { name: "Connect Trello" }));
    const dialog = screen.getByRole("dialog");
    await user.type(within(dialog).getByLabelText("API key"), "k3y");
    await user.type(within(dialog).getByLabelText("Token"), "t0k");
    await user.click(within(dialog).getByRole("button", { name: "Connect Trello" }));
    expect(await within(dialog).findByText("Trello rejected the API key or token.")).toBeInTheDocument();
  });

  it("says what stops when each tool is disconnected", async () => {
    list = { data: [tool("trello"), tool("asana")], isLoading: false, isError: false };
    disconnect.mockResolvedValue(undefined);
    const user = userEvent.setup();
    render(<IntegrationsPage />);
    await user.click(screen.getByRole("button", { name: "Disconnect Trello" }));
    expect(screen.getByText(/Sending cards to Trello stops/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: "Disconnect Asana" }));
    expect(screen.getByText(/Sending cards to Asana stops/)).toBeInTheDocument();
  });

  it("lets a manager test them but not connect", () => {
    role = "manager";
    list = { data: [tool("trello")], isLoading: false, isError: false };
    render(<IntegrationsPage />);
    expect(within(card("Trello")).getByRole("button", { name: "Test Trello" })).toBeInTheDocument();
    expect(within(card("Asana")).queryByRole("button", { name: /Connect/ })).not.toBeInTheDocument();
  });
});
