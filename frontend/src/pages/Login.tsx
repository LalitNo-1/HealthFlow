import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { ErrorBox, Loading } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { ROLE_LABEL } from "../lib/format";
import type { Role } from "../lib/types";

const WHAT_THEY_DO: Record<Role, string> = {
  bed_manager: "Oversees turnover; handles escalations; can use the kill switch and replay demos.",
  housekeeping_supervisor: "Handles cleaning SLA breaches, missed inspections and failed inspections.",
  clinical_staff: "Receives clinical requests the automation refused to act on.",
  ops_admin: "Kill switch, queue pause and demo replay. Cannot resolve exceptions.",
  viewer: "Read-only.",
};

export function Login() {
  const { user, login, mode, loading } = useAuth();
  const location = useLocation();
  const [error, setError] = useState<unknown>(null);
  const personas = useQuery({
    enabled: mode === "dev",
    queryKey: ["personas"],
    queryFn: () => api<{ staff_id: string; display_name: string; roles: Role[] }[]>("/auth/personas"),
  });
  const from = (location.state as { from?: string } | null)?.from ?? "/cases";
  if (user) return <Navigate to={from} replace />;
  if (loading) return <Loading />;

  if (mode === "entra") {
    return (
      <div className="login">
        <div className="login-card card">
          <div className="brand">
            <span className="brand-mark" aria-hidden="true">✚</span>
            <div>
              <div className="brand-name">HealthFlow Control Center</div>
              <div className="brand-sub">CareFlow AI · synthetic data only</div>
            </div>
          </div>
          <h1>Sign in</h1>
          <p className="muted">Use your organisation account. What you can do depends on the HealthFlow role assigned to you in Entra ID.</p>
          <ErrorBox error={error} prefix="Sign-in failed" />
          <button type="button" className="btn btn-primary" onClick={() => login().catch(setError)}>Sign in with Microsoft</button>
        </div>
      </div>
    );
  }

  return (
    <div className="login">
      <div className="login-card card">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">✚</span>
          <div>
            <div className="brand-name">HealthFlow Control Center</div>
            <div className="brand-sub">CareFlow AI · synthetic data only</div>
          </div>
        </div>
        <h1>Sign in as a demo persona</h1>
        <p className="muted">
          Local development sign-in. Each persona is synthetic and sees the actions its role allows.
          Production uses Microsoft Entra ID.
        </p>
        <ErrorBox error={error || personas.error} />
        {personas.isLoading && <Loading />}
        <ul className="persona-list">
          {personas.data?.map((p) => (
            <li key={p.staff_id}>
              <button
                type="button"
                className="persona"
                onClick={() => login(p.staff_id).catch(setError)}
              >
                <span className="persona-name">{p.display_name}</span>
                <span className="persona-role">{p.roles.map((r) => ROLE_LABEL[r]).join(", ")} · {p.staff_id}</span>
                <span className="persona-desc">{p.roles.map((r) => WHAT_THEY_DO[r]).join(" ")}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
