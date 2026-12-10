import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Badge, Card, ErrorBox, Loading, PageHeader } from "../components/ui";
import { api } from "../lib/api";
import { CONTROL_ROLES, useAuth } from "../lib/auth";
import { useFlags } from "../lib/queries";
import type { Flag } from "../lib/types";

const INFO: Record<Flag["key"], { title: string; on: string; off: string }> = {
  kill_switch: {
    title: "Kill switch",
    on: "All automated actions stop immediately, including any in flight. Events keep arriving and are queued; nothing is lost.",
    off: "Automation resumes and works through the queued events.",
  },
  queue_paused: {
    title: "Queue pause",
    on: "The agent stops picking up new events. Ingest still accepts and stores them.",
    off: "The agent resumes processing the queue.",
  },
};

export function Controls() {
  const { hasRole } = useAuth();
  const canControl = hasRole(...CONTROL_ROLES);
  const flags = useFlags();
  const audit = useQuery({ queryKey: ["audit-verify"], queryFn: () => api<{ chain_ok: boolean; first_bad_entry_id: number | null }>("/control/audit/verify") });
  return (
    <>
      <PageHeader title="Operational controls" subtitle="Changes are audited with your staff ID." />
      {!canControl && <div className="alert alert-info" role="note">Read-only: changing these needs the Bed manager or Ops admin role.</div>}
      <ErrorBox error={flags.error} />
      {flags.isLoading ? <Loading /> : (
        <div className="grid-2">
          {flags.data?.map((f) => <FlagCard key={f.key} flag={f} canControl={canControl} />)}
        </div>
      )}
      <Card title="Audit log integrity" actions={<button type="button" className="btn" onClick={() => audit.refetch()}>Re-verify</button>}>
        <ErrorBox error={audit.error} />
        {audit.data && (audit.data.chain_ok
          ? <Badge tone="good">Hash chain intact</Badge>
          : <Badge tone="critical">Chain broken at entry {audit.data.first_bad_entry_id}</Badge>)}
        <p className="muted small">The audit log is append-only and hash-chained; any edit or deletion breaks the chain.</p>
      </Card>
    </>
  );
}

function FlagCard({ flag, canControl }: { flag: Flag; canControl: boolean }) {
  const qc = useQueryClient();
  const [reason, setReason] = useState("");
  const [confirming, setConfirming] = useState(false);
  const info = INFO[flag.key];
  const m = useMutation({
    mutationFn: (enabled: boolean) => api(`/control/flags/${flag.key}`, { method: "PUT", json: { enabled, reason: reason || null } }),
    onSuccess: () => { setConfirming(false); setReason(""); qc.invalidateQueries(); },
  });
  const next = !flag.enabled;
  return (
    <Card title={info.title} className={flag.enabled ? "card-alert" : ""}>
      <p>
        <Badge tone={flag.enabled ? "critical" : "good"}>{flag.enabled ? "ON" : "OFF"}</Badge>{" "}
        <span className="muted small">Last set by {flag.updated_by}{flag.reason ? `: ${flag.reason}` : ""}</span>
      </p>
      <p className="small">{next ? info.on : info.off}</p>
      {canControl && !confirming && (
        <button type="button" className={`btn ${next ? "btn-danger" : "btn-primary"}`} onClick={() => setConfirming(true)}>
          {next ? `Turn ${info.title.toLowerCase()} ON` : `Turn ${info.title.toLowerCase()} OFF`}
        </button>
      )}
      {canControl && confirming && (
        <div className="confirm">
          <label className="block">
            Reason (recorded in the audit log)
            <input value={reason} maxLength={200} onChange={(e) => setReason(e.target.value)} placeholder="e.g. connector incident drill" />
          </label>
          <div className="modal-actions">
            <button type="button" className="btn btn-ghost" onClick={() => setConfirming(false)}>Cancel</button>
            <button type="button" className={`btn ${next ? "btn-danger" : "btn-primary"}`} disabled={m.isPending} onClick={() => m.mutate(next)}>
              Confirm: turn {next ? "ON" : "OFF"}
            </button>
          </div>
          <ErrorBox error={m.error} prefix="Could not change" />
        </div>
      )}
    </Card>
  );
}
