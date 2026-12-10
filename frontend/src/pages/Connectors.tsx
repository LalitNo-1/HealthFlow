import { DeadLetters } from "../components/DeadLetters";
import { Badge, Card, ErrorBox, Loading, PageHeader } from "../components/ui";
import { fmtDuration, fmtTime, humanize } from "../lib/format";
import { useConnectors } from "../lib/queries";

const LABEL: Record<string, string> = {
  sandbox_ehr: "EHR (sandbox)", bed_management: "Bed Management", housekeeping: "Housekeeping",
  staff_portal: "Staff Portal", resources: "Resources (equipment, porters)",
};

function tone(s: string) {
  return s === "up" ? "good" : s === "degraded" || s === "paused" ? "warning" : "critical";
}

export function ConnectorsPage() {
  const q = useConnectors();
  const c = q.data;
  return (
    <>
      <PageHeader title="System health" subtitle={c ? `Checked ${fmtTime(c.checked_at)}` : undefined} />
      <ErrorBox error={q.error} />
      {q.isLoading || !c ? <Loading /> : (
        <>
          <Card title="Hospital system connectors">
            {!c.hospital_systems_reachable && (
              <div className="alert alert-critical" role="alert">The hospital systems endpoint is unreachable.</div>
            )}
            <ul className="tiles">
              {c.connectors.map((x) => (
                <li key={x.name} className="tile">
                  <div className="tile-title">{LABEL[x.name] ?? x.name}</div>
                  <Badge tone={tone(x.status)}>{humanize(x.status)}</Badge>
                </li>
              ))}
            </ul>
          </Card>
          <div className="grid-2">
            <Card title="Agent worker">
              <dl className="facts">
                <dt>Status</dt><dd><Badge tone={tone(c.worker.status)}>{humanize(c.worker.status)}</Badge></dd>
                <dt>Last heartbeat</dt><dd>{c.worker.seconds_since_heartbeat === null ? "never" : `${fmtDuration(c.worker.seconds_since_heartbeat)} ago`}</dd>
                <dt>LLM</dt><dd className="mono">{String(c.worker.details?.llm ?? "—")}</dd>
                <dt>Policy version</dt><dd className="mono">{String(c.worker.details?.policy_version ?? "—")}</dd>
              </dl>
            </Card>
            <Card title="Event queue">
              <dl className="facts">
                <dt>Waiting to process</dt><dd>{c.queue.pending}</dd>
                <dt>Oldest waiting</dt><dd>{c.queue.oldest_pending_age_seconds === null ? "—" : fmtDuration(c.queue.oldest_pending_age_seconds)}</dd>
                <dt>Dead-lettered (invalid/untrusted)</dt><dd>{c.queue.dead_letters}</dd>
              </dl>
            </Card>
          </div>
          <DeadLetters />
        </>
      )}
    </>
  );
}
