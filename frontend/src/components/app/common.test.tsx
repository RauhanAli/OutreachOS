import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";

import { BarSeries } from "./charts";
import { EmailStatusBadge, Field, JobProgress, KindBadge, ScorePill, StatCard, StatusBadge } from "./common";

const wrap = (ui: React.ReactElement) => render(<TooltipProvider>{ui}</TooltipProvider>);

describe("data-honesty components", () => {
  it("never shows a guessed email as verified", () => {
    wrap(<EmailStatusBadge status="guessed" />);
    expect(screen.getByText("Guessed")).toBeInTheDocument();
    expect(screen.queryByText("Verified")).not.toBeInTheDocument();
  });

  it("labels measured vs estimated metrics", () => {
    wrap(<><KindBadge kind="measured" /><KindBadge kind="estimate" /><KindBadge kind="ai_assessment" /></>);
    expect(screen.getByText("Measured")).toBeInTheDocument();
    expect(screen.getByText("Estimate")).toBeInTheDocument();
    expect(screen.getByText("AI assessment")).toBeInTheDocument();
  });

  it("stat cards carry their metric kind", () => {
    wrap(<StatCard label="Cost per qualified lead" value="$0.42" metric={{ value: 0.42, kind: "estimate", note: "AI spend only" }} />);
    expect(screen.getByText("Cost per qualified lead")).toBeInTheDocument();
    expect(screen.getByText("Estimate")).toBeInTheDocument();
  });

  it("shows unscored leads explicitly", () => {
    wrap(<><ScorePill score={null} /><ScorePill score={82} /></>);
    expect(screen.getByText("Not scored")).toBeInTheDocument();
    expect(screen.getByText("82")).toBeInTheDocument();
  });

  it("humanises statuses", () => {
    wrap(<StatusBadge status="pending_approval" />);
    expect(screen.getByText("Pending approval")).toBeInTheDocument();
  });
});

describe("JobProgress", () => {
  const base = { id: "j", kind: "k", progress: 2, total: 5, result: null, error: null, subject_type: null, subject_id: null, created_at: "", finished_at: null };
  it("shows progress while running", () => {
    render(<JobProgress job={{ ...base, status: "running" }} label="Researching" />);
    expect(screen.getByRole("status")).toHaveTextContent("Researching");
    expect(screen.getByText("2/5")).toBeInTheDocument();
  });
  it("shows the error when a job fails", () => {
    render(<JobProgress job={{ ...base, status: "failed", error: "Apollo is not connected" }} label="Discovering" />);
    expect(screen.getByText("Failed")).toBeInTheDocument();
    expect(screen.getByText("Apollo is not connected")).toBeInTheDocument();
  });
});

describe("Field", () => {
  it("associates its label with the control", () => {
    render(<Field label="Sender email"><input /></Field>);
    expect(screen.getByLabelText("Sender email")).toBeInstanceOf(HTMLInputElement);
  });
  it("uses a fieldset for groups", () => {
    render(<Field label="Send days" group><input type="checkbox" aria-label="Mon" /></Field>);
    expect(screen.getByRole("group", { name: "Send days" })).toBeInTheDocument();
  });
});

describe("BarSeries", () => {
  it("states plainly when there is no data instead of drawing an empty chart", () => {
    render(<BarSeries data={[{ date: "2026-11-01", sent: 0 }]} x="date" y="sent" valueLabel="emails sent" />);
    expect(screen.getByText("No emails sent recorded in this period")).toBeInTheDocument();
  });
});
