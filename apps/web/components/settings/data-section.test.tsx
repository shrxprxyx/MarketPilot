import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { DataSection } from "@/components/settings/data-section";
import { ApiError } from "@/lib/api/problem";

const download = vi.fn();
const remove = vi.fn();
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("@/lib/api/tenant-data", () => ({
  downloadAgencyExport: (...a: unknown[]) => download(...a),
  deleteAgency: (...a: unknown[]) => remove(...a),
}));

const tenant = {
  id: "t",
  name: "Acme Agency",
  slug: "acme-agency",
  plan: "free",
  branding: { logo_url: null, primary_color: null, report_footer: null },
};

beforeEach(() => {
  download.mockReset();
  remove.mockReset();
});

describe("DataSection", () => {
  it("downloads the export using the agency slug", async () => {
    download.mockResolvedValue(undefined);
    const user = userEvent.setup();
    render(<DataSection tenant={tenant} />);
    await user.click(screen.getByRole("button", { name: /download export/i }));
    expect(download).toHaveBeenCalledWith("acme-agency");
  });

  it("keeps delete disabled until the agency name is typed exactly", async () => {
    const user = userEvent.setup();
    render(<DataSection tenant={tenant} />);
    const button = screen.getByRole("button", { name: "Delete agency" });
    expect(button).toBeDisabled();
    await user.type(screen.getByLabelText(/to confirm/i), "acme agency");
    expect(button).toBeDisabled();
    await user.clear(screen.getByLabelText(/to confirm/i));
    await user.type(screen.getByLabelText(/to confirm/i), "Acme Agency");
    expect(button).toBeEnabled();
  });

  it("shows the server's reason when deletion fails", async () => {
    remove.mockRejectedValue(new ApiError(403, "Forbidden", "Only admins can do that."));
    const user = userEvent.setup();
    render(<DataSection tenant={tenant} />);
    await user.type(screen.getByLabelText(/to confirm/i), "Acme Agency");
    await user.click(screen.getByRole("button", { name: "Delete agency" }));
    expect(await screen.findByText("Only admins can do that.")).toBeInTheDocument();
    expect(remove).toHaveBeenCalledWith("Acme Agency");
  });
});
