import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../lib/api";
import { CONTROL_ROLES, useAuth } from "../lib/auth";
import { fmtTime, humanize } from "../lib/format";
import { useDeadLetters } from "../lib/queries";
import type { DeadLetter } from "../lib/types";
import { Badge, Card, Empty, ErrorBox, Loading, Mono } from "./ui";

type Action = "replay" | "discard";

const STATUS_TONE = { open: "warning", replayed: "good", discarded: "neutral" } as const;

/** Supervised dead-letter review: who, why, and what happened, never the raw payload. */
export function DeadLetters() {
  const [status, setStatus] = useState("open");
  const q = useDeadLetters(status);
  const { hasRole } = useAuth();
  const canAct = hasRole(...CONTROL_ROLES);
  return (
    <Card
      title="Dead letters"
      actions={
        <label className="inline">
          Show{" "}
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="open">Open</option>
            <option value="replayed">Replayed</option>
            <option value="discarded">Discarded</option>
            <option value="">All</option>
          </select>
        </label>
      }
    >
      <p className="muted small">
        Rejected at <b>ingest</b>: bad input; fix it at the source, then discard here. Given up on by the <b>worker</b>
        (e.g. a connector outage): replay once the cause is fixed. A replay is reconciled like any delivery, so it can
        never create a second work order, and it never takes over a turnover that staff already own.
      </p>
      <ErrorBox error={q.error} />
      {q.isLoading ? <Loading /> : !q.data?.length ? <Empty>No {status || ""} dead letters.</Empty> : (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr><th>Received</th><th>Event</th><th>Stage</th><th>Reason</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr>
            </thead>
            <tbody>
              {q.data.map((d) => (
                <tr key={d.id}>
                  <td className="nowrap">{d.received_at ? fmtTime(d.received_at) : "—"}</td>
                  <td>
                    {humanize(d.event_type ?? "unparseable")}
                    {d.source && <div className="muted small">from {humanize(d.source)}</div>}
                    {d.correlation_id && <div className="small"><Mono>{d.correlation_id}</Mono></div>}
                  </td>
                  <td>{d.stage === "worker" ? "Worker" : "Ingest"}</td>
                  <td>
                    <Mono>{d.reason_code}</Mono>
                    {d.issues.slice(0, 2).map((i, n) => <div key={n} className="muted small">{i.message}</div>)}
                  </td>
                  <td>
                    <Badge tone={STATUS_TONE[d.status]}>{humanize(d.status)}</Badge>
                    {d.resolved_by && (
                      <div className="muted small">by {d.resolved_by}{d.resolution_reason ? `: “${d.resolution_reason}”` : ""}</div>
                    )}
                    {d.replay_outcome && <ReplayOutcome o={d.replay_outcome} />}
                  </td>
                  <td>{d.status === "open" && canAct && <DeadLetterActions d={d} />}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {!canAct && <p className="muted small">Replay and discard need the Bed manager or Ops admin role.</p>}
    </Card>
  );
}

function ReplayOutcome({ o }: { o: NonNullable<DeadLetter["replay_outcome"]> }) {
  const text = o.inbox_status === "accepted" ? "queued for processing"
    : o.inbox_status === "processed" ? "processed"
    : `ignored: ${humanize(o.reason ?? "")}`;
  return <div className="small">Replay: {text}</div>;
}

function DeadLetterActions({ d }: { d: DeadLetter }) {
  const qc = useQueryClient();
  const [action, setAction] = useState<Action | null>(null);
  const [reason, setReason] = useState("");
  const m = useMutation({
    mutationFn: (a: Action) => api(`/dead-letters/${d.id}/${a}`, { method: "POST", json: { reason } }),
    onSuccess: () => { setAction(null); setReason(""); qc.invalidateQueries(); },
  });
  const close = () => { setAction(null); m.reset(); };
  return (
    <div className="exc-actions">
      {d.replayable && <button type="button" className="btn btn-primary" onClick={() => setAction("replay")}>Replay…</button>}
      <button type="button" className="btn" onClick={() => setAction("discard")}>Discard…</button>
      {action && (
        <div className="modal-backdrop" role="presentation" onClick={close}>
          <div role="dialog" aria-modal="true" aria-labelledby={`dl-${d.id}`} className="modal" onClick={(e) => e.stopPropagation()}>
            <h3 id={`dl-${d.id}`}>{action === "replay" ? "Replay" : "Discard"}: {humanize(d.reason_code)}</h3>
            <p className="muted small">
              {action === "replay"
                ? "Puts the original event back in the queue. Only do this once the cause (e.g. a connector outage) is fixed."
                : "Closes this item without processing it. The record stays for the audit trail."}
            </p>
            <label className="block">
              Reason (required, synthetic data only, no patient details)
              <textarea maxLength={200} rows={2} value={reason} onChange={(e) => setReason(e.target.value)} />
            </label>
            <ErrorBox error={m.error} prefix={`Could not ${action}`} />
            <div className="modal-actions">
              <button type="button" className="btn btn-ghost" onClick={close}>Cancel</button>
              <button type="button" className="btn btn-primary" disabled={m.isPending || reason.trim().length < 5}
                onClick={() => m.mutate(action)}>
                {action === "replay" ? "Replay" : "Discard"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
