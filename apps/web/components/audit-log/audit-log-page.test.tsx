import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AuditLogPage } from "@/components/audit-log/audit-log-page";

let role: "admin" | "manager" | "member" = "admin";
vi.mock("@/lib/auth/session-store", () => ({
  useSession: (sel: (s: unknown) => unknown) =>
    sel({ me: { user_id: "u1", role, email: "a@x.com", tenant_id: "t", tenant_name: "T" } }),
}));

const entry = (over = {}) => ({
  id: "e1",
  actor_id: "u1",
  action: "client.created",
  entity: "client",
  entity_id: "c1",
  meta: { name: "Brew Co" },
  ip: "10.0.0.1",
  created_at: "2026-12-01T10:00:00Z",
  ...over,
});
let log: Record<string, unknown>;
const fetchNextPage = vi.fn();
const logArgs = vi.fn();
vi.mock("@/lib/queries/audit-log", () => ({
  useAuditLog: (filters: unknown, enabled: boolean) => {
    logArgs(filters, enabled);
    return log;
  },
}));
vi.mock("@/lib/queries/members", () => ({
  useMembers: () => ({ data: [{ user_id: "u1", email: "a@x.com" }] }),
}));

const loaded = (items: unknown[], over = {}) => ({
  data: { pages: [{ items, next_cursor: null }] },
  isLoading: false,
  isError: false,
  hasNextPage: false,
  isFetchingNextPage: false,
  fetchNextPage,
  ...over,
});

beforeEach(() => {
  role = "admin";
  log = loaded([entry()]);
  fetchNextPage.mockReset();
  logArgs.mockReset();
});

describe("AuditLogPage", () => {
  it("lists entries with who did what, the details and the address", () => {
    log = loaded([entry(), entry({ id: "e2", actor_id: null, action: "job.cancelled", meta: null, ip: null })]);
    render(<AuditLogPage />);
    const rows = screen.getAllByRole("listitem");
    expect(within(rows[0]).getByText("client.created")).toBeInTheDocument();
    expect(within(rows[0]).getByText("a@x.com")).toBeInTheDocument();
    expect(within(rows[0]).getByText(/name: Brew Co · from 10\.0\.0\.1/)).toBeInTheDocument();
    expect(within(rows[1]).getByText("System")).toBeInTheDocument();
  });

  it("names someone who is no longer a member", () => {
    log = loaded([entry({ actor_id: "gone" })]);
    render(<AuditLogPage />);
    expect(screen.getByText("Former member")).toBeInTheDocument();
  });

  it("does not request the log for non-admins and explains why", () => {
    role = "manager";
    render(<AuditLogPage />);
    expect(logArgs).toHaveBeenCalledWith(expect.anything(), false);
    expect(screen.getByText(/only admins can read the audit log/i)).toBeInTheDocument();
  });

  it("filters by action and entity, and clears the filters", async () => {
    render(<AuditLogPage />);
    await userEvent.type(screen.getByLabelText("Action"), " client.created ");
    await userEvent.type(screen.getByLabelText("Entity"), "client");
    await userEvent.click(screen.getByRole("button", { name: "Filter" }));
    expect(logArgs).toHaveBeenLastCalledWith({ action: "client.created", entity: "client" }, true);
    await userEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(logArgs).toHaveBeenLastCalledWith({ action: "", entity: "" }, true);
    expect(screen.getByLabelText("Action")).toHaveValue("");
  });

  it("loads more when there is another page", async () => {
    log = loaded([entry()], { hasNextPage: true });
    render(<AuditLogPage />);
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(fetchNextPage).toHaveBeenCalledTimes(1);
  });

  it("shows loading, empty and error states", () => {
    log = { isLoading: true, isError: false };
    const { rerender } = render(<AuditLogPage />);
    expect(screen.getByTestId("audit-skeleton")).toBeInTheDocument();
    log = loaded([]);
    rerender(<AuditLogPage />);
    expect(screen.getByText("No entries found.")).toBeInTheDocument();
    log = { isLoading: false, isError: true };
    rerender(<AuditLogPage />);
    expect(screen.getByRole("alert")).toHaveTextContent(/could not load the audit log/i);
  });
});
