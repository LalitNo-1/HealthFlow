import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { CaseStateBadge } from "../components/CaseState";
import { Card, Empty, ErrorBox, Loading, PageHeader } from "../components/ui";
import { STATE_LABEL, fmtAgo, humanize } from "../lib/format";
import { useCases } from "../lib/queries";
import type { CaseState, CaseSummary } from "../lib/types";

// "Needs attention" first: escalations, then waiting on inspection, then in-flight, then done.
const ORDER: Record<CaseState, number> = {
  escalated: 0, awaiting_approval: 1, executing: 2, planned: 3, validated: 4, received: 5, verified: 6,
};

export function Cases() {
  const [state, setState] = useState("");
  const [bed, setBed] = useState("");
  const [openOnly, setOpenOnly] = useState(false);
  const cases = useCases({ state: state || undefined });

  const rows = useMemo(() => {
    let r = cases.data ?? [];
    if (bed) r = r.filter((c) => c.bed_id.toLowerCase().includes(bed.toLowerCase()));
    if (openOnly) r = r.filter((c) => c.state !== "verified" && c.state !== "escalated");
    return [...r].sort((a, b) => ORDER[a.state] - ORDER[b.state] || b.created_at.localeCompare(a.created_at));
  }, [cases.data, bed, openOnly]);

  return (
    <>
      <PageHeader
        title="Turnover cases"
        subtitle="One case per bed turnover: discharge → vacancy → cleaning → inspection sign-off → ready (verified). Updates live."
      />
      <Card>
        <div className="filters" role="search">
          <label>
            State
            <select value={state} onChange={(e) => setState(e.target.value)}>
              <option value="">All states</option>
              {(Object.keys(STATE_LABEL) as CaseState[]).map((s) => (
                <option key={s} value={s}>{STATE_LABEL[s]}</option>
              ))}
            </select>
          </label>
          <label>
            Bed
            <input value={bed} onChange={(e) => setBed(e.target.value)} placeholder="e.g. 3A-01" />
          </label>
          <label className="check">
            <input type="checkbox" checked={openOnly} onChange={(e) => setOpenOnly(e.target.checked)} />
            In progress only
          </label>
          <span className="muted push">{rows.length} case{rows.length === 1 ? "" : "s"}</span>
        </div>
        <ErrorBox error={cases.error} />
        {cases.isLoading ? <Loading /> : rows.length === 0 ? <Empty>No cases yet. Events arrive from the hospital systems (try the Demo page).</Empty> : (
          <CaseTable rows={rows} />
        )}
      </Card>
    </>
  );
}

export function CaseTable({ rows }: { rows: CaseSummary[] }) {
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th>Bed</th><th>State</th><th>Stage / reason</th><th>Cleaning</th><th>Work order</th><th>Updated</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((c) => (
            <tr key={c.id} className={c.state === "escalated" ? "row-attn" : undefined}>
              <td>
                <Link to={`/cases/${c.id}`} className="strong">{c.bed_id}</Link>
                <div className="muted small">{c.ward}</div>
              </td>
              <td><CaseStateBadge state={c.state} reason={c.escalation_reason} /></td>
              <td>{c.escalation_reason ? <span className="strong">{humanize(c.escalation_reason)}</span> : humanize(c.stage)}</td>
              <td>
                {humanize(c.cleaning_category)}
                {c.isolation_flag ? <span className="tag" title="Isolation-flagged bed">isolation</span> : null}
                {c.priority ? <div className="muted small">{c.priority}</div> : null}
              </td>
              <td className="mono small">{c.work_order_id ?? "—"}</td>
              <td className="muted small" title={c.updated_at ?? c.created_at}>{fmtAgo(c.updated_at ?? c.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
