import { useState } from "react";
import { BarList } from "../components/BarList";
import { Badge, Card, ErrorBox, Loading, PageHeader } from "../components/ui";
import { STATE_LABEL, fmtMinutes, fmtTime, humanize } from "../lib/format";
import { useKpis } from "../lib/queries";
import type { CaseState } from "../lib/types";

function Stat({ label, value, sub, tone }: { label: string; value: string; sub?: string; tone?: "good" | "critical" }) {
  return (
    <div className="stat">
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      {sub && <div className="stat-sub">{tone ? <Badge tone={tone}>{sub}</Badge> : sub}</div>}
    </div>
  );
}

export function KpisPage() {
  const [win, setWin] = useState<number | null>(null);
  const q = useKpis(win);
  const k = q.data;
  return (
    <>
      <PageHeader
        title="Turnover KPIs"
        subtitle={k ? `Computed ${fmtTime(k.generated_at)} from ${k.cases_total} case${k.cases_total === 1 ? "" : "s"}.` : undefined}
        actions={
          <label>
            Window{" "}
            <select value={win ?? ""} onChange={(e) => setWin(e.target.value ? Number(e.target.value) : null)}>
              <option value="">All time</option>
              <option value="1">Last hour</option>
              <option value="24">Last 24 hours</option>
              <option value="168">Last 7 days</option>
            </select>
          </label>
        }
      />
      <ErrorBox error={q.error} />
      {q.isLoading || !k ? <Loading /> : (
        <>
          <div className="stats">
            <Stat label="Median vacancy → ready" value={fmtMinutes(k.median_minutes.vacancy_to_ready)} sub={`${k.verified_turnovers} verified turnovers`} />
            <Stat label="False-ready updates" value={String(k.false_ready_updates)}
              sub={k.false_ready_updates === 0 ? "Zero: every ready had a sign-off" : "Investigate now"}
              tone={k.false_ready_updates === 0 ? "good" : "critical"} />
            <Stat label="Housekeeping SLA" value={k.housekeeping_sla.compliance_pct === null ? "—" : `${k.housekeeping_sla.compliance_pct}%`}
              sub={`${k.housekeeping_sla.within_sla}/${k.housekeeping_sla.completed} cleaned within ${fmtMinutes(k.housekeeping_sla.sla_minutes)}`} />
            <Stat label="Bed-state read-back match" value={k.bed_state_consistency.match_pct === null ? "—" : `${k.bed_state_consistency.match_pct}%`}
              sub={`${k.bed_state_consistency.readback_mismatch} mismatch of ${k.bed_state_consistency.readback_checks} checks`} />
            <Stat label="Open exceptions" value={String(k.open_exceptions)} sub="Awaiting staff" />
          </div>
          <div className="grid-2">
            <Card title="Median minutes per step">
              <BarList
                label="Median minutes per turnover step"
                valueLabel="Median"
                format={(v) => fmtMinutes(v)}
                data={([
                  ["discharge_to_ready", "Discharge → ready"],
                  ["vacancy_to_work_order", "Vacancy → work order"],
                  ["work_order_to_cleaned", "Work order → cleaned"],
                  ["cleaned_to_signoff", "Cleaned → sign-off"],
                ] as const).filter(([key]) => k.median_minutes[key] !== null)
                  .map(([key, label]) => ({ key, label, value: k.median_minutes[key] as number }))}
              />
            </Card>
            <Card title="Cases by state">
              <BarList
                label="Cases by state"
                data={Object.entries(k.cases_by_state).sort((a, b) => b[1] - a[1])
                  .map(([s, n]) => ({ key: s, label: STATE_LABEL[s as CaseState] ?? s, value: n }))}
              />
            </Card>
            <Card title="Escalations by reason">
              <BarList
                label="Escalations by reason"
                data={Object.entries(k.escalations_by_reason).sort((a, b) => b[1] - a[1])
                  .map(([r, n]) => ({ key: r, label: humanize(r), value: n }))}
              />
            </Card>
          </div>
        </>
      )}
    </>
  );
}
