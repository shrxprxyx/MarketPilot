import { render, screen } from "@testing-library/react";
import { PublicReportView } from "@/components/reports/public-report";
import type { PublicReport } from "@/lib/reports-snapshot";

const report = (branding: Partial<PublicReport["branding"]> = {}): PublicReport => ({
  period_start: "2026-03-01",
  period_end: "2026-03-31",
  data: {
    client: { name: "Acme Shoes", website: null },
    period: { start: "2026-03-01", end: "2026-03-31", previous_start: "2026-02-01", previous_end: "2026-02-28" },
    summary: { sentences: ["Sessions up 12.3% to 1,820 (was 1,620)."] },
  },
  insights: {
    summary: "A strong month.",
    wins: [{ text: "Sessions rose.", metric: "traffic.sessions" }],
    concerns: [],
    next_steps: [],
  },
  branding: { name: "Pixel Agency", logo_url: null, primary_color: "#c2410c", report_footer: "Pixel Agency, hello@pixel.example", ...branding },
});

describe("PublicReportView", () => {
  it("shows the agency's name, the report and its footer, with no app navigation", () => {
    render(<PublicReportView report={report()} token="tok" />);
    expect(screen.getByText("Pixel Agency", { selector: "p" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Acme Shoes · 2026-03" })).toBeInTheDocument();
    expect(screen.getByText("Sessions up 12.3% to 1,820 (was 1,620).")).toBeInTheDocument();
    expect(screen.getByText("Sessions rose.")).toBeInTheDocument();
    expect(screen.getByRole("contentinfo")).toHaveTextContent("Pixel Agency, hello@pixel.example");
    expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
    expect(screen.queryByText(/Left out/)).not.toBeInTheDocument();
  });

  it("never names this product", () => {
    const { container } = render(<PublicReportView report={report()} token="tok" />);
    expect(container.textContent?.toLowerCase()).not.toContain("marketpilot");
  });

  it("links the PDF through the same-origin API address, with the token escaped", () => {
    render(<PublicReportView report={report()} token="a/b c" />);
    const link = screen.getByRole("link", { name: "Download PDF" });
    expect(link).toHaveAttribute("href", "/api/public/reports/a%2Fb%20c/pdf");
    expect(link).toHaveClass("print:hidden");
  });

  it("uses the logo as the name when there is one, without telling its host who is reading", () => {
    render(<PublicReportView report={report({ logo_url: "https://pixel.example/logo.png" })} token="tok" />);
    const logo = screen.getByRole("img", { name: "Pixel Agency" });
    expect(logo).toHaveAttribute("src", "https://pixel.example/logo.png");
    expect(logo).toHaveAttribute("referrerpolicy", "no-referrer");
    expect(screen.queryByText("Pixel Agency", { selector: "p" })).not.toBeInTheDocument();
  });

  it("applies the tenant's colour only when it is a plain hex colour", () => {
    const { container, rerender } = render(<PublicReportView report={report()} token="tok" />);
    const root = container.firstElementChild as HTMLElement;
    expect(root.style.getPropertyValue("--primary")).toBe("#c2410c");
    expect(screen.getByRole("heading", { level: 1 })).toHaveStyle({ color: "#c2410c" });
    rerender(<PublicReportView report={report({ primary_color: "red; background:url(x)" })} token="tok" />);
    expect((container.firstElementChild as HTMLElement).style.getPropertyValue("--primary")).toBe("");
  });

  it("leaves out the footer when the agency set none", () => {
    render(<PublicReportView report={report({ report_footer: null })} token="tok" />);
    expect(screen.queryByRole("contentinfo")).not.toBeInTheDocument();
  });
});
