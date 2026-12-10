export type Role = "bed_manager" | "housekeeping_supervisor" | "clinical_staff" | "ops_admin" | "viewer";

export interface User {
  staff_id: string;
  display_name: string;
  roles: Role[];
}

export type CaseState =
  | "received" | "validated" | "planned" | "executing" | "awaiting_approval" | "verified" | "escalated";

export interface Milestones {
  discharge_at: string | null;
  vacancy_at: string | null;
  work_order_created_at: string | null;
  cleaned_at: string | null;
  signed_off_at: string | null;
  ready_at: string | null;
}

export interface CaseSummary {
  id: string;
  bed_id: string;
  ward: string | null;
  encounter_id: string | null;
  state: CaseState;
  stage: string;
  priority: string | null;
  cleaning_category: string | null;
  isolation_flag: boolean | null;
  work_order_id: string | null;
  escalation_reason: string | null;
  policy_version: string;
  correlation_id: string;
  created_at: string;
  updated_at: string | null;
  closed_at: string | null;
  milestones: Milestones;
}

export type EvidenceKind = "source_fact" | "model_hypothesis" | "policy_decision";

export interface Evidence {
  id: number;
  kind: EvidenceKind;
  source: string;
  summary: string;
  evidence_ref: string | null;
  data: Record<string, unknown> | null;
  created_at: string;
}

export interface ExceptionItem {
  id: string;
  case_id: string | null;
  bed_id?: string;
  ward?: string | null;
  reason_code: string;
  assigned_role: Role;
  status: "open" | "acknowledged" | "resolved";
  summary: string;
  correlation_id: string;
  created_at: string;
  acknowledged_at: string | null;
  acknowledged_by: string | null;
  resolved_at: string | null;
  resolved_by: string | null;
  resolution_code: string | null;
  resolution_note: string | null;
  can_act: boolean;
}

export interface CaseDetail extends CaseSummary {
  evidence: Evidence[];
  receipts: { id: string; action: string; target: string; idempotency_key: string; status: string;
    attempts: number; external_ref: string | null; last_error_code: string | null }[];
  verifications: { check: string; expected: unknown; observed: unknown; result: string; checked_at: string }[];
  approvals: { id: string; type: string; status: string; due_at: string | null; decided_by: string | null;
    evidence_ref: string | null }[];
  exceptions: ExceptionItem[];
  audit: { id: number; at: string; actor: string; action: string; outcome: string;
    details: Record<string, unknown> | null }[];
}

export interface ApprovalRow {
  id: string;
  case_id: string;
  bed_id: string;
  ward: string | null;
  type: string;
  status: string;
  requested_at: string;
  due_at: string | null;
  seconds_remaining: number | null;
  work_order_id: string | null;
  cleaning_category: string | null;
  case_state: CaseState;
  case_stage: string;
}

export interface Kpis {
  window_hours: number | null;
  generated_at: string;
  cases_total: number;
  cases_by_state: Record<string, number>;
  escalations_by_reason: Record<string, number>;
  verified_turnovers: number;
  median_minutes: Record<
    "vacancy_to_ready" | "discharge_to_ready" | "vacancy_to_work_order" | "work_order_to_cleaned" | "cleaned_to_signoff",
    number | null
  >;
  housekeeping_sla: { sla_minutes: number; completed: number; within_sla: number; compliance_pct: number | null };
  bed_state_consistency: { readback_checks: number; readback_match: number; readback_mismatch: number;
    match_pct: number | null };
  false_ready_updates: number;
  open_exceptions: number;
}

export interface Connectors {
  checked_at: string;
  hospital_systems_reachable: boolean;
  connectors: { name: string; status: string }[];
  worker: { status: "up" | "down" | "paused"; last_seen_at: string | null; seconds_since_heartbeat: number | null;
    details: Record<string, unknown> | null };
  queue: { pending: number; oldest_pending_age_seconds: number | null; dead_letters: number };
}

export interface Flag {
  key: "kill_switch" | "queue_paused";
  enabled: boolean;
  reason: string | null;
  updated_by: string;
}

export interface Scenario {
  name: string;
  title: string;
  acceptance: string | null;
  bed_id: string;
  expected: string;
  steps: number;
}

export interface ScenarioRun {
  run_id: string;
  scenario: string;
  title: string;
  bed_id: string;
  status: "running" | "passed" | "failed" | "error";
  total_steps: number;
  steps: { index: number; op: string; status: string; detail: string }[];
  requested_by: string | null;
  started_at: string;
  finished_at: string | null;
  error?: string;
  correlation_id?: string;
}

export interface DeadLetter {
  id: number;
  event_id: string | null;
  correlation_id: string | null;
  source: string | null;
  event_type: string | null;
  reason_code: string;
  issues: { code: string; field: string | null; message: string }[];
  status: "open" | "replayed" | "discarded";
  received_at: string | null;
  raw_retained: boolean;
  stage: "ingest" | "worker";
  replayable: boolean;
  resolved_at: string | null;
  resolved_by: string | null;
  resolution_reason: string | null;
  replay_outcome: { inbox_status: string; reason: string | null; replay_count: number } | null;
}
