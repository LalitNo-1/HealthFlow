import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { BarList } from "../components/BarList";
import { ExceptionActions } from "../components/ExceptionActions";
import { Layout } from "../components/Layout";
import { fmtDuration, fmtMinutes, humanize, stateTone } from "../lib/format";
import type { ExceptionItem } from "../lib/types";
import { CaseDetailPage } from "../pages/CaseDetail";
import { Login } from "../pages/Login";
import { PERSONA, mockApi, renderApp } from "./utils";

const EXC: ExceptionItem = {
  id: "11111111-1111-1111-1111-111111111111", case_id: "c1", bed_id: "SYN-BED-3A-01", reason_code: "CLINICAL_REQUEST",
  assigned_role: "clinical_staff", status: "open", summary: "Free text contained a clinical request.",
  correlation_id: "corr-x", created_at: new Date().toISOString(), acknowledged_at: null, acknowledged_by: null,
  resolved_at: null, resolved_by: null, resolution_code: null, resolution_note: null, can_act: true,
};

describe("format", () => {
  it("humanizes codes and durations", () => {
    expect(humanize("INSPECTION_TIMEOUT")).toBe("Inspection timeout");
    expect(fmtDuration(-90)).toBe("1m 30s overdue");
    expect(fmtMinutes(0.5)).toBe("30 s");
    expect(stateTone("verified")).toBe("good");
    expect(stateTone("escalated")).toBe("critical");
  });
});

describe("BarList", () => {
  const data = [{ key: "a", label: "Alpha", value: 3 }, { key: "b", label: "Beta", value: 1 }];
  it("labels bars directly, shows a tooltip on hover, and has a table view", async () => {
    render(<BarList data={data} label="Test chart" />);
    const bars = screen.getByRole("list", { name: "Test chart" });
    expect(within(bars).getByText("Alpha")).toBeInTheDocument();
    fireEvent.mouseEnter(screen.getByLabelText("Alpha: 3"));
    expect(screen.getByRole("tooltip")).toHaveTextContent("75% of 4");
    await userEvent.click(screen.getByRole("button", { name: "Show table" }));
    expect(screen.getByRole("table")).toHaveTextContent("Beta125%");
  });
});

describe("Login", () => {
  it("lists synthetic personas and signs in", async () => {
    mockApi({
      "GET /auth/personas": [PERSONA],
      "POST /auth/dev-login": { access_token: "tok-1", user: PERSONA },
    });
    renderApp(<Login />, { path: "/login", route: "/login", signedIn: false });
    await userEvent.click(await screen.findByRole("button", { name: /Demo Clinical Staff/ }));
    await waitFor(() => expect(sessionStorage.getItem("careflow.token")).toBe("tok-1"));
    expect(await screen.findByText("elsewhere")).toBeInTheDocument(); // redirected into the app
  });
});

describe("ExceptionActions", () => {
  it("only offers actions to the assigned role", () => {
    mockApi({});
    renderApp(<ExceptionActions x={{ ...EXC, can_act: false }} />);
    expect(screen.getByText("Assigned to Clinical staff")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Resolve/ })).not.toBeInTheDocument();
  });

  it("resolves with an allowlisted code and an optional note", async () => {
    const calls = mockApi({ "GET /auth/me": PERSONA, "POST /exceptions/*": { ...EXC, status: "resolved" } });
    renderApp(<ExceptionActions x={EXC} />);
    await userEvent.click(screen.getByRole("button", { name: "Resolve…" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("does not change the bed");
    await userEvent.selectOptions(within(dialog).getByRole("combobox"), "referred_to_clinical_team");
    await userEvent.type(within(dialog).getByRole("textbox"), "Passed to ward team");
    await userEvent.click(within(dialog).getByRole("button", { name: "Resolve" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.path).toBe(`/exceptions/${EXC.id}/resolve`);
    expect(post.body).toEqual({ resolution_code: "referred_to_clinical_team", note: "Passed to ward team" });
    expect(post.headers.get("Authorization")).toBe("Bearer test-token");
    expect(post.headers.get("x-correlation-id")).toMatch(/^corr-ui-/);
  });
});

describe("Layout", () => {
  it("shows a halt banner when the kill switch is on, and the synthetic-data banner always", async () => {
    mockApi({
      "GET /auth/me": PERSONA,
      "GET /control/flags": [
        { key: "kill_switch", enabled: true, reason: "drill", updated_by: "staff:SYN-STAFF-904" },
        { key: "queue_paused", enabled: true, reason: null, updated_by: "staff:SYN-STAFF-904" },
      ],
      "GET /exceptions*": [EXC],
      "GET /approvals": [],
      "GET /demo/scenarios": new Response("{}", { status: 404 }),
    });
    renderApp(<Layout />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Kill switch is ON");
    expect(screen.getByRole("note")).toHaveTextContent("SYNTHETIC DATA ONLY");
    expect(await screen.findByTitle("Open items assigned to your role")).toHaveTextContent("1");
    expect(screen.queryByRole("link", { name: "Demo" })).not.toBeInTheDocument(); // demo mode off
  });
});

describe("CaseDetail", () => {
  it("keeps facts, model hypotheses and policy decisions visibly separate", async () => {
    const ev = (id: number, kind: string, summary: string) =>
      ({ id, kind, source: "x", summary, evidence_ref: null, data: null, created_at: new Date().toISOString() });
    mockApi({
      "GET /auth/me": PERSONA,
      "GET /cases/c1": {
        id: "c1", bed_id: "SYN-BED-3A-07", ward: "SYN-WARD-3A", encounter_id: "SYN-ENC-1", state: "verified",
        stage: "done", priority: "urgent", cleaning_category: "isolation_deep_clean", isolation_flag: true,
        work_order_id: "SYN-WO-1", escalation_reason: null, policy_version: "p1", correlation_id: "corr-1",
        created_at: new Date().toISOString(), updated_at: null, closed_at: null,
        milestones: { discharge_at: null, vacancy_at: null, work_order_created_at: null, cleaned_at: null, signed_off_at: null, ready_at: null },
        evidence: [ev(1, "source_fact", "Bed vacant_dirty"), ev(2, "model_hypothesis", "Proposed standard clean"),
          ev(3, "policy_decision", "PLAN_OVERRIDDEN_MIN_STANDARD")],
        receipts: [], verifications: [], approvals: [], exceptions: [], audit: [],
      },
    });
    renderApp(<CaseDetailPage />, { path: "/cases/:id", route: "/cases/c1" });
    expect(await screen.findByText("Proposed standard clean")).toBeInTheDocument();
    expect(screen.getByText("Proposed standard clean").closest("li")).toHaveClass("kind-model_hypothesis");
    await userEvent.click(screen.getByLabelText(/Model hypotheses \(1\)/));
    expect(screen.queryByText("Proposed standard clean")).not.toBeInTheDocument();
    expect(screen.getByText("PLAN_OVERRIDDEN_MIN_STANDARD")).toBeInTheDocument();
  });
});
