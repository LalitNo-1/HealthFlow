import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../lib/api";
import { ROLE_LABEL, humanize } from "../lib/format";
import type { ExceptionItem } from "../lib/types";
import { ErrorBox } from "./ui";

export const RESOLUTION_CODES = [
  ["handled_manually", "Handled manually in the source systems"],
  ["referred_to_clinical_team", "Referred to the clinical team"],
  ["no_action_needed", "No action needed"],
  ["duplicate_or_stale", "Duplicate or stale"],
] as const;

export function ExceptionActions({ x }: { x: ExceptionItem }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [code, setCode] = useState<string>(RESOLUTION_CODES[0][0]);
  const [note, setNote] = useState("");
  const refresh = () => qc.invalidateQueries();
  const ack = useMutation({ mutationFn: () => api(`/exceptions/${x.id}/acknowledge`, { method: "POST" }), onSuccess: refresh });
  const resolve = useMutation({
    mutationFn: () => api(`/exceptions/${x.id}/resolve`, { method: "POST", json: { resolution_code: code, note: note || null } }),
    onSuccess: () => { setOpen(false); refresh(); },
  });

  if (x.status === "resolved") {
    return <span className="muted small">Resolved by {x.resolved_by}: {humanize(x.resolution_code)}{x.resolution_note ? ` — “${x.resolution_note}”` : ""}</span>;
  }
  if (!x.can_act) {
    return <span className="muted small">Assigned to {ROLE_LABEL[x.assigned_role]}</span>;
  }
  return (
    <div className="exc-actions">
      {x.status === "open" && (
        <button type="button" className="btn" disabled={ack.isPending} onClick={() => ack.mutate()}>Acknowledge</button>
      )}
      <button type="button" className="btn btn-primary" onClick={() => setOpen(true)}>Resolve…</button>
      <ErrorBox error={ack.error} prefix="Action failed" />
      {open && (
        <div className="modal-backdrop" role="presentation" onClick={() => setOpen(false)}>
          <div role="dialog" aria-modal="true" aria-labelledby={`res-${x.id}`} className="modal" onClick={(e) => e.stopPropagation()}>
            <h3 id={`res-${x.id}`}>Resolve: {humanize(x.reason_code)}</h3>
            <p className="muted small">
              This records your decision and closes the item. It does not change the bed or the work order. Do that in
              the source systems. This turnover stays manual; the next patient in this bed is automated as normal.
            </p>
            <label className="block">
              Resolution
              <select value={code} onChange={(e) => setCode(e.target.value)}>
                {RESOLUTION_CODES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            </label>
            <label className="block">
              Note (optional, synthetic data only, no patient details)
              <textarea maxLength={500} rows={3} value={note} onChange={(e) => setNote(e.target.value)} />
            </label>
            <ErrorBox error={resolve.error} prefix="Could not resolve" />
            <div className="modal-actions">
              <button type="button" className="btn btn-ghost" onClick={() => setOpen(false)}>Cancel</button>
              <button type="button" className="btn btn-primary" disabled={resolve.isPending} onClick={() => resolve.mutate()}>
                Resolve
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
