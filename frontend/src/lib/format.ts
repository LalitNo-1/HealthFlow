import type { CaseState } from "./types";

export const ROLE_LABEL: Record<string, string> = {
  bed_manager: "Bed manager",
  housekeeping_supervisor: "Housekeeping supervisor",
  clinical_staff: "Clinical staff",
  ops_admin: "Ops admin",
  viewer: "Viewer",
};

export const STATE_LABEL: Record<CaseState, string> = {
  received: "Received",
  validated: "Validated",
  planned: "Planned",
  executing: "In progress",
  awaiting_approval: "Awaiting inspection",
  verified: "Ready (verified)",
  escalated: "Escalated to staff",
};

/** Status tone for a case state: drives the badge colour AND its icon (never colour alone). */
export function stateTone(s: CaseState): "good" | "warning" | "critical" | "neutral" | "info" {
  if (s === "verified") return "good";
  if (s === "escalated") return "critical";
  if (s === "awaiting_approval") return "warning";
  if (s === "executing" || s === "planned") return "info";
  return "neutral";
}

export function humanize(code: string | null | undefined): string {
  if (!code) return "—";
  return code.replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase());
}

export function fmtTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function fmtAgo(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "—";
  const s = Math.round((now - new Date(iso).getTime()) / 1000);
  if (Math.abs(s) < 60) return `${s}s ago`;
  if (Math.abs(s) < 3600) return `${Math.round(s / 60)}m ago`;
  if (Math.abs(s) < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

export function fmtDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "—";
  const neg = seconds < 0;
  const s = Math.abs(Math.round(seconds));
  const out = s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
  return neg ? `${out} overdue` : out;
}

export function fmtMinutes(m: number | null | undefined): string {
  if (m === null || m === undefined) return "—";
  if (m < 1) return `${Math.round(m * 60)} s`;
  if (m < 120) return `${m.toFixed(m < 10 ? 1 : 0)} min`;
  return `${(m / 60).toFixed(1)} h`;
}
