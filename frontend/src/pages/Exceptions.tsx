import { useState } from "react";
import { Link } from "react-router-dom";
import { ExceptionActions } from "../components/ExceptionActions";
import { Badge, Card, Empty, ErrorBox, Loading, PageHeader } from "../components/ui";
import { useAuth } from "../lib/auth";
import { ROLE_LABEL, fmtAgo, humanize } from "../lib/format";
import { useExceptions } from "../lib/queries";

export function Exceptions() {
  const { user, hasRole } = useAuth();
  const actsOnExceptions = hasRole("bed_manager", "housekeeping_supervisor", "clinical_staff");
  const [mine, setMine] = useState(actsOnExceptions);
  const [status, setStatus] = useState("unresolved");
  const q = useExceptions({ mine, status: status === "unresolved" || status === "" ? undefined : status });
  const rows = (q.data ?? []).filter((x) => status !== "unresolved" || x.status !== "resolved");

  return (
    <>
      <PageHeader
        title="Exception queue"
        subtitle="Everything the automation would not or could not do itself, routed to the role that owns it."
      />
      <Card>
        <div className="filters">
          <div className="segmented" role="group" aria-label="Scope">
            <button type="button" aria-pressed={mine} className={mine ? "on" : ""} onClick={() => setMine(true)} disabled={!actsOnExceptions}>
              My role{user ? ` (${user.roles.map((r) => ROLE_LABEL[r]).join(", ")})` : ""}
            </button>
            <button type="button" aria-pressed={!mine} className={!mine ? "on" : ""} onClick={() => setMine(false)}>All roles</button>
          </div>
          <label>
            Status
            <select value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="unresolved">Open + acknowledged</option>
              <option value="open">Open</option>
              <option value="acknowledged">Acknowledged</option>
              <option value="resolved">Resolved</option>
              <option value="">All</option>
            </select>
          </label>
          <span className="muted push">{rows.length} item{rows.length === 1 ? "" : "s"}</span>
        </div>
        <ErrorBox error={q.error} />
        {q.isLoading ? <Loading /> : rows.length === 0 ? <Empty>Nothing here. 🎉</Empty> : (
          <ul className="exc-list">
            {rows.map((x) => (
              <li key={x.id} className={`exc exc-${x.status}`}>
                <div className="exc-head">
                  <Badge tone={x.status === "resolved" ? "good" : x.status === "acknowledged" ? "warning" : "critical"}>{humanize(x.status)}</Badge>
                  <strong>{humanize(x.reason_code)}</strong>
                  {x.case_id && <Link to={`/cases/${x.case_id}`}>{x.bed_id ?? "case"}</Link>}
                  <span className="muted small">→ {ROLE_LABEL[x.assigned_role]}</span>
                  <span className="muted small push" title={x.created_at}>{fmtAgo(x.created_at)}</span>
                </div>
                <p>{x.summary}</p>
                {x.acknowledged_by && x.status !== "resolved" && <p className="muted small">Acknowledged by {x.acknowledged_by}</p>}
                <ExceptionActions x={x} />
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}
