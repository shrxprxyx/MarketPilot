import { render, screen } from "@testing-library/react";
import { Insights } from "@/components/reports/insights";
import type { ReportInsights } from "@/lib/reports-snapshot";

const insights: ReportInsights = {
  summary: "A strong month.",
  summary_warnings: [],
  wins: [{ text: "Sessions rose.", metric: "traffic.sessions", warnings: [] }],
  concerns: [{ text: "Revenue grew 47%.", metric: "x", warnings: ["The figure 47% is not in this report's data."] }],
  next_steps: [],
};

describe("Insights", () => {
  it("shows the summary and each group that has something, and flags a figure that is not in the data", () => {
    render(<Insights insights={insights} />);
    expect(screen.getByRole("heading", { name: "Insights" })).toBeInTheDocument();
    expect(screen.getByText("A strong month.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Wins" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Concerns" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Next steps" })).not.toBeInTheDocument();
    const flagged = screen.getByText("Revenue grew 47%.").closest("li")!;
    expect(flagged).toHaveTextContent("The figure 47% is not in this report's data.");
    expect(flagged).toHaveTextContent("left out of the PDF and the share link");
    expect(screen.getByText("Sessions rose.").closest("li")).not.toHaveTextContent("Check before sharing");
  });

  it("flags a written summary whose figure is not in the data", () => {
    render(<Insights insights={{ ...insights, summary_warnings: ["The figure 9,999 is not in this report's data."] }} />);
    expect(screen.getByText("A strong month.").closest("p")).toHaveTextContent("The figure 9,999");
  });

  it("draws no flag for what a share link carries, which has none", () => {
    const shared: ReportInsights = {
      summary: "A strong month.",
      wins: [{ text: "Sessions rose.", metric: "traffic.sessions" }],
      concerns: [],
      next_steps: [],
    };
    render(<Insights insights={shared} />);
    expect(screen.queryByText(/Check before sharing/)).not.toBeInTheDocument();
    expect(screen.getByText("Sessions rose.")).toBeInTheDocument();
  });

  it("draws nothing when there is neither a summary nor an insight", () => {
    const { container } = render(
      <Insights insights={{ summary: null, wins: [], concerns: [], next_steps: [] }} />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});
