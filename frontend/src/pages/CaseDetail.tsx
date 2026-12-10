import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { CaseStateBadge } from "../components/CaseState";
import { ExceptionActions } from "../components/ExceptionActions";
import { Badge, Card, ErrorBox, Loading, Mono, PageHeader } from "../components/ui";
import { fmtMinutes, fmtTime, humanize } from "../lib/format";
import { useCase } from "../lib/queries";
import type { CaseDetail, Evidence, EvidenceKind } from "../lib/types";

// The three kinds of evidence are kept visibly separate: what the systems SAID (facts), what
// the model SUGGESTED (hypotheses, never acted on directly), and what the rules DECIDED.
const KIND: Record<EvidenceKind, { label: string; short: string; help: string }> = {
  source_fact: { label: "Source facts", short: "Fact", help: "Read from an authoritative hospital system or event." },
  model_hypothesis: { label: "Model hypotheses", short: "Model", help: "LLM suggestion. Never executed directly; checked by policy." },
  policy_decision: { label: "Policy decisions", short: "Policy", help: "Deterministic rule outcome from the policy gateway or verifier." },
};

const MILESTONES: [keyof CaseDetail["milestones"], string][] = [
  ["discharge_at", "Discharge confirmed"],
  ["vacancy_at", "Bed vacated"],
  ["work_order_created_at", "Work order created"],
  ["cleaned_at", "Cleaning completed"],
  ["signed_off_at", "Inspection signed off"],
  ["ready_at", "Bed ready (verified)"],
];

export function CaseDetailPage() {
  const { id = "" } = useParams();
  const q = useCase(id);
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <ErrorBox error={q.error ?? "not found"} />;
  const c = q.data;
  return (
    <>
      <p className="crumbs"><Link to="/cases">← All cases</Link></p>
      <PageHeader
        title={`${c.bed_id} turnover`}
        subtitle={<>{c.ward} · encounter <Mono>{c.encounter_id ?? "—"}</Mono> · correlation <Mono>{c.correlation_id}</Mono></>}
        actions={<CaseStateBadge state={c.state} reason={c.escalation_reason} />}
      />
      {c.state === "escalated" && (
        <div className="alert alert-critical" role="status">
          <strong>Escalated: {humanize(c.escalation_reason)}.</strong> Automation has stopped for this turnover; staff own it now.
        </div>
      )}
      <div className="grid-2">
        <Card title="Plan">
          <dl className="facts">
            <dt>Stage</dt><dd>{humanize(c.stage)}</dd>
            <dt>Cleaning</dt><dd>{humanize(c.cleaning_category)} {c.isolation_flag ? <span className="tag">isolation</span> : null}</dd>
            <dt>Priority</dt><dd>{humanize(c.priority)}</dd>
            <dt>Work order</dt><dd><Mono>{c.work_order_id ?? "—"}</Mono></dd>
            <dt>Policy version</dt><dd><Mono>{c.policy_version}</Mono></dd>
          </dl>
        </Card>
        <Card title="Milestones">
          <ol className="milestones">
            {MILESTONES.map(([k, label], i) => {
              const at = c.milestones[k];
              const prev = i > 0 ? c.milestones[MILESTONES[i - 1][0]] : null;
              const mins = at && prev ? (new Date(at).getTime() - new Date(prev).getTime()) / 60000 : null;
              return (
                <li key={k} className={at ? "done" : ""}>
                  <span className="ms-dot" aria-hidden="true">{at ? "✓" : "○"}</span>
                  <span className="ms-label">{label}</span>
                  <span className="ms-time muted small">{at ? fmtTime(at) : "pending"}{mins !== null && mins >= 0 ? ` · +${fmtMinutes(mins)}` : ""}</span>
                </li>
              );
            })}
          </ol>
        </Card>
      </div>

      {c.exceptions.length > 0 && (
        <Card title="Staff exceptions">
          <ul className="exc-list">
            {c.exceptions.map((x) => (
              <li key={x.id}>
                <div><Badge tone={x.status === "resolved" ? "good" : "critical"}>{humanize(x.status)}</Badge>{" "}
                  <strong>{humanize(x.reason_code)}</strong></div>
                <p>{x.summary}</p>
                <ExceptionActions x={x} />
              </li>
            ))}
          </ul>
        </Card>
      )}

      <EvidenceTimeline evidence={c.evidence} />

      <div className="grid-2">
        <Card title="External writes (receipts)">
          {c.receipts.length === 0 ? <p className="empty">No writes.</p> : (
            <table className="table compact">
              <thead><tr><th>Action</th><th>Status</th><th className="num">Attempts</th><th>Idempotency key</th></tr></thead>
              <tbody>
                {c.receipts.map((r) => (
                  <tr key={r.id}>
                    <td>{humanize(r.action)}<div className="muted small mono">{r.target}</div></td>
                    <td><Badge tone={r.status === "succeeded" ? "good" : r.status === "failed" ? "critical" : "warning"}>{r.status}</Badge>
                      {r.last_error_code ? <div className="muted small">{r.last_error_code}</div> : null}</td>
                    <td className="num">{r.attempts}</td>
                    <td className="mono small break">{r.idempotency_key}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
        <Card title="Read-back verification">
          {c.verifications.length === 0 ? <p className="empty">No read-backs yet.</p> : (
            <table className="table compact">
              <thead><tr><th>Check</th><th>Expected</th><th>Observed</th><th>Result</th></tr></thead>
              <tbody>
                {c.verifications.map((v, i) => (
                  <tr key={i}>
                    <td>{humanize(v.check)}</td>
                    <td className="mono small break">{compact(v.expected)}</td>
                    <td className="mono small break">{compact(v.observed)}</td>
                    <td><Badge tone={v.result === "match" ? "good" : "critical"}>{v.result}</Badge></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </div>

      <details className="card audit">
        <summary><h2>Audit trail ({c.audit.length})</h2></summary>
        <table className="table compact">
          <thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Outcome</th></tr></thead>
          <tbody>
            {c.audit.map((a) => (
              <tr key={a.id}>
                <td className="small">{fmtTime(a.at)}</td>
                <td className="mono small">{a.actor}</td>
                <td>{a.action}</td>
                <td>{a.outcome}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </>
  );
}

// Read-back payloads carry bookkeeping (versions, timestamps); the status is what matters.
function compact(v: unknown): string {
  if (v && typeof v === "object" && "status" in v) return String((v as { status: unknown }).status);
  return JSON.stringify(v);
}

function EvidenceTimeline({ evidence }: { evidence: Evidence[] }) {
  const [shown, setShown] = useState<Record<EvidenceKind, boolean>>({ source_fact: true, model_hypothesis: true, policy_decision: true });
  const counts = evidence.reduce<Record<string, number>>((a, e) => ({ ...a, [e.kind]: (a[e.kind] ?? 0) + 1 }), {});
  const rows = evidence.filter((e) => shown[e.kind]);
  return (
    <Card
      title="Evidence timeline"
      actions={
        <div className="kind-filters" role="group" aria-label="Show evidence kinds">
          {(Object.keys(KIND) as EvidenceKind[]).map((k) => (
            <label key={k} className={`kind-toggle kind-${k}`} title={KIND[k].help}>
              <input type="checkbox" checked={shown[k]} onChange={(e) => setShown({ ...shown, [k]: e.target.checked })} />
              {KIND[k].label} ({counts[k] ?? 0})
            </label>
          ))}
        </div>
      }
    >
      <ol className="timeline">
        {rows.map((e) => (
          <li key={e.id} className={`tl-item kind-${e.kind}`}>
            <span className="tl-kind">{KIND[e.kind].short}</span>
            <div className="tl-body">
              <div className="tl-summary">{e.summary}</div>
              <div className="muted small">{e.source} · {fmtTime(e.created_at)}{e.evidence_ref ? <> · ref <Mono>{e.evidence_ref}</Mono></> : null}</div>
            </div>
          </li>
        ))}
      </ol>
    </Card>
  );
}
