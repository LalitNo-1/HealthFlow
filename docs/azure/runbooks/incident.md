# Runbook: incident response

## Severity

| Sev | Example | First move |
|---|---|---|
| 1 | Any bed marked ready without inspection sign-off; any suspected real patient data; a credential or token exposure | **Kill switch ON** right away, then page the on-call |
| 2 | Read-back mismatches, connector down, worker not heartbeating > 5 min, DLQ growing | Queue pause or kill switch as needed; investigate |
| 3 | Degraded latency, a single failed case | Investigate in hours |

## First 15 minutes

1. **Contain.** Kill switch ON ([runbook](kill-switch.md)). Write the reason down.
2. **Scope.** Control Center → KPIs (`false_ready_updates`, read-back match), Exceptions, Health. `GET /api/control/audit/verify` checks that the hash chain is intact.
3. **Correlate.** Every case, audit row, log line and trace shares a correlation id. Use App Insights → Transaction search for the trace, and Log Analytics for the redacted logs.
4. **Communicate.** Tell the bed management desk that turnover is manual. Record a timeline.

## Suspected real data (Sev 1)

- Kill switch ON and queue pause ON.
- Do not copy the payload anywhere: not chat, not tickets.
- Find the row by correlation id. Follow the data-protection officer's procedure for removal. `audit_log` is append-only by design, but it stores hashes and codes, not payloads.
- Find which source sent it and block that identity's `Events.Write` assignment.

## Credential or identity compromise

There are no stored secrets. Remove the identity's role assignments, rotate the federated credential if the GitHub OIDC app is involved, and review the Entra sign-in logs and Azure Activity Log.

## Afterwards

A blameless review. Add the failing case to the Phase 2 scenario suite, so the regression is caught in CI.
