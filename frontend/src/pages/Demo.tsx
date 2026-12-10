import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Badge, Card, ErrorBox, Loading, PageHeader } from "../components/ui";
import { api } from "../lib/api";
import { CONTROL_ROLES, useAuth } from "../lib/auth";
import { humanize } from "../lib/format";
import { useCases, useScenarios } from "../lib/queries";
import type { ScenarioRun } from "../lib/types";

export function Demo() {
  const { hasRole } = useAuth();
  const canRun = hasRole(...CONTROL_ROLES);
  const scenarios = useScenarios();
  const [runId, setRunId] = useState<string | null>(null);
  const start = useMutation({
    mutationFn: (name: string) => api<ScenarioRun>(`/demo/scenarios/${name}/run`, { method: "POST" }),
    onSuccess: (r) => setRunId(r.run_id),
  });
  const run = useQuery({
    queryKey: ["run", runId],
    queryFn: () => api<ScenarioRun>(`/demo/runs/${runId}`),
    enabled: !!runId,
    refetchInterval: (q) => (q.state.data?.status === "running" ? 1000 : false),
  });
  const running = run.data?.status === "running";

  return (
    <>
      <PageHeader
        title="Demo: replay a scenario"
        subtitle="Drives the synthetic hospital systems exactly as the careflow-sim CLI does. The real agent loop reacts."
      />
      <div className="alert alert-warning" role="note">
        Local demo only. Replaying resets the synthetic hospital systems (new synthetic patients). Case history is kept.
      </div>
      {!canRun && <div className="alert alert-info" role="note">Running scenarios needs the Bed manager or Ops admin role.</div>}
      <ErrorBox error={scenarios.error || start.error} />
      <div className="grid-2">
        <Card title="Scenarios">
          {scenarios.isLoading ? <Loading /> : (
            <ul className="scenario-list">
              {scenarios.data?.map((s) => (
                <li key={s.name}>
                  <div>
                    <strong>{s.title}</strong>
                    <div className="muted small">{s.acceptance ? `Acceptance ${s.acceptance} · ` : ""}{s.bed_id} · {s.steps} steps</div>
                    <div className="small">{s.expected}</div>
                  </div>
                  <button type="button" className="btn btn-primary" disabled={!canRun || running || start.isPending} onClick={() => start.mutate(s.name)}>
                    Run
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card title="Run progress">
          {!run.data ? <p className="empty">Pick a scenario to run.</p> : <RunView run={run.data} />}
        </Card>
      </div>
    </>
  );
}

function RunView({ run }: { run: ScenarioRun }) {
  const cases = useCases({ bed_id: run.bed_id });
  const latest = cases.data?.[0];
  const tone = run.status === "passed" ? "good" : run.status === "running" ? "info" : "critical";
  return (
    <>
      <p>
        <strong>{run.title}</strong> <Badge tone={tone}>{humanize(run.status)}</Badge>{" "}
        <span className="muted small">{run.steps.length}/{run.total_steps} steps</span>
      </p>
      <progress max={run.total_steps} value={run.steps.length} aria-label="Scenario progress" />
      {run.error && <div className="alert alert-critical">{run.error}</div>}
      <ol className="steps">
        {run.steps.map((s) => (
          <li key={s.index}>
            <Badge tone={s.status === "PASS" ? "good" : s.status === "SKIP" ? "neutral" : "critical"}>{s.status}</Badge>{" "}
            <span className="mono small">{s.op}</span> <span className="small">{s.detail}</span>
          </li>
        ))}
      </ol>
      {latest && <p>Latest case for {run.bed_id}: <Link to={`/cases/${latest.id}`}>open case →</Link></p>}
    </>
  );
}
