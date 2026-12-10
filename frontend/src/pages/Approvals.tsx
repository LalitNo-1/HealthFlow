import { Link } from "react-router-dom";
import { Badge, Card, Empty, ErrorBox, Loading, PageHeader } from "../components/ui";
import { fmtDuration, fmtTime, humanize } from "../lib/format";
import { useApprovals } from "../lib/queries";

export function Approvals() {
  const q = useApprovals();
  return (
    <>
      <PageHeader
        title="Inspection approvals"
        subtitle="Beds that are cleaned and waiting for an inspector's sign-off. The bed is never marked ready without it."
      />
      <div className="alert alert-info" role="note">
        <strong>Sign-off happens in the Staff Portal, not here.</strong> HealthFlow only accepts inspection evidence
        from the Staff Portal (the authoritative source), from a rostered inspector, for the matching work order.
        If the deadline passes, the case escalates to the housekeeping supervisor.
      </div>
      <Card>
        <ErrorBox error={q.error} />
        {q.isLoading ? <Loading /> : !q.data?.length ? <Empty>No beds are waiting for inspection.</Empty> : (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Bed</th><th>Work order</th><th>Cleaning</th><th>Waiting since</th><th>Time left</th></tr></thead>
              <tbody>
                {q.data.map((a) => {
                  const s = a.seconds_remaining;
                  const tone = s === null ? "neutral" : s < 0 ? "critical" : s < 300 ? "warning" : "good";
                  return (
                    <tr key={a.id}>
                      <td><Link to={`/cases/${a.case_id}`} className="strong">{a.bed_id}</Link><div className="muted small">{a.ward}</div></td>
                      <td className="mono small">{a.work_order_id}</td>
                      <td>{humanize(a.cleaning_category)}</td>
                      <td className="small">{fmtTime(a.requested_at)}</td>
                      <td><Badge tone={tone}>{s === null ? "no deadline" : fmtDuration(s)}</Badge><div className="muted small">due {fmtTime(a.due_at)}</div></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}
