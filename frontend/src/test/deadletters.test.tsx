import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { DeadLetters } from "../components/DeadLetters";
import type { DeadLetter } from "../lib/types";
import { PERSONA, mockApi, renderApp } from "./utils";

const BASE: DeadLetter = {
  id: 7, event_id: "evt-1", correlation_id: "corr-abc", source: "bed_management", event_type: "vacancy_confirmed",
  reason_code: "PROCESSING_FAILED", issues: [{ code: "PROCESSING_FAILED", field: null, message: "TransientToolError" }],
  status: "open", received_at: new Date().toISOString(), raw_retained: true, stage: "worker", replayable: true,
  resolved_at: null, resolved_by: null, resolution_reason: null, replay_outcome: null,
};
const INGEST: DeadLetter = { ...BASE, id: 8, stage: "ingest", replayable: false, reason_code: "UNSUPPORTED_VERSION" };
const MANAGER = { staff_id: "SYN-STAFF-901", display_name: "Demo Bed Manager", roles: ["bed_manager"] };

describe("DeadLetters", () => {
  it("offers replay only for worker dead letters, and requires a reason", async () => {
    const calls = mockApi({
      "GET /auth/me": MANAGER,
      "GET /dead-letters*": [BASE, INGEST],
      "POST /dead-letters/7/replay": { ...BASE, status: "replayed" },
    });
    renderApp(<DeadLetters />);
    const rows = await screen.findAllByRole("row");
    expect(within(rows[1]).getByRole("button", { name: "Replay…" })).toBeInTheDocument();
    expect(within(rows[2]).queryByRole("button", { name: "Replay…" })).not.toBeInTheDocument();
    expect(within(rows[2]).getByRole("button", { name: "Discard…" })).toBeInTheDocument();

    await userEvent.click(within(rows[1]).getByRole("button", { name: "Replay…" }));
    const dialog = screen.getByRole("dialog");
    const submit = within(dialog).getByRole("button", { name: "Replay" });
    expect(submit).toBeDisabled();
    await userEvent.type(within(dialog).getByRole("textbox"), "bed API restored");
    await userEvent.click(submit);
    const post = calls.find((c) => c.method === "POST");
    expect(post).toMatchObject({ path: "/dead-letters/7/replay", body: { reason: "bed API restored" } });
  });

  it("is read-only without a control role and shows replay outcomes", async () => {
    mockApi({
      "GET /auth/me": PERSONA,
      "GET /dead-letters*": [{ ...BASE, status: "replayed", resolved_by: "SYN-STAFF-901", resolution_reason: "restored",
        replay_outcome: { inbox_status: "ignored", reason: "BED_HELD_FOR_STAFF", replay_count: 1 } }],
    });
    renderApp(<DeadLetters />);
    expect(await screen.findByText("Replay: ignored: Bed held for staff")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Replay|Discard/ })).not.toBeInTheDocument();
    expect(screen.getByText(/need the Bed manager or Ops admin role/)).toBeInTheDocument();
  });
});
