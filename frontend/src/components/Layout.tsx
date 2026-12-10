import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "../lib/auth";
import { ROLE_LABEL } from "../lib/format";
import { useApprovals, useExceptions, useFlags, useScenarios } from "../lib/queries";

export function Layout() {
  const { user, logout } = useAuth();
  const flags = useFlags();
  const mine = useExceptions({ mine: true });
  const approvals = useApprovals();
  const demo = useScenarios();
  const kill = flags.data?.find((f) => f.key === "kill_switch");
  const paused = flags.data?.find((f) => f.key === "queue_paused");
  const myOpen = mine.data?.filter((x) => x.status !== "resolved").length ?? 0;

  return (
    <div className="shell">
      <div className="synthetic-banner" role="note">
        SYNTHETIC DATA ONLY · No real patient information · Automation never makes clinical decisions
      </div>
      {kill?.enabled && (
        <div className="alert alert-critical halt-banner" role="alert">
          <strong>⚠ Kill switch is ON.</strong> No automated actions are executing; incoming events are queued.
          {kill.reason ? ` Reason: ${kill.reason}.` : ""} Set by {kill.updated_by}.
        </div>
      )}
      {!kill?.enabled && paused?.enabled && (
        <div className="alert alert-warning halt-banner" role="status">
          <strong>◷ Queue paused.</strong> Events are accepted and stored but not processed.
        </div>
      )}
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">✚</span>
          <div>
            <div className="brand-name">HealthFlow Control Center</div>
            <div className="brand-sub">CareFlow AI · bed turnover</div>
          </div>
        </div>
        <nav className="nav" aria-label="Main">
          <NavLink to="/cases">Cases</NavLink>
          <NavLink to="/approvals">
            Approvals{approvals.data?.length ? <span className="count">{approvals.data.length}</span> : null}
          </NavLink>
          <NavLink to="/exceptions">
            Exceptions{myOpen ? <span className="count count-alert" title="Open items assigned to your role">{myOpen}</span> : null}
          </NavLink>
          <NavLink to="/kpis">KPIs</NavLink>
          <NavLink to="/connectors">Health</NavLink>
          <NavLink to="/controls">Controls</NavLink>
          {demo.isSuccess && <NavLink to="/demo">Demo</NavLink>}
        </nav>
        <div className="userbox">
          <div>
            <div className="user-name">{user?.display_name}</div>
            <div className="user-role">{user?.roles.map((r) => ROLE_LABEL[r]).join(", ")} · {user?.staff_id}</div>
          </div>
          <button type="button" className="btn btn-ghost" onClick={logout}>Sign out</button>
        </div>
      </header>
      <main className="main">
        <Outlet />
      </main>
    </div>
  );
}
