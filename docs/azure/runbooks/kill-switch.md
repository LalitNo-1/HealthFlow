# Runbook: kill switch and queue pause

| Flag | Effect | Who |
|---|---|---|
| `kill_switch` | **No external writes.** The policy gateway blocks every action before execution; cases raise exceptions to staff. Reading and ingest continue. | `HealthFlow.BedManager`, `HealthFlow.OpsAdmin` |
| `queue_paused` | The worker stops receiving. Events are still accepted and relayed to Service Bus, and nothing is lost. | same |

## When to use

- **Kill switch:** any suspected wrong write (a bed status that doesn't match reality, `false_ready_updates > 0`, read-back mismatches), a connector misbehaving, model misbehaviour, or a security incident.
- **Queue pause:** a downstream outage, a DB maintenance window, or a backlog investigation.

## Turn on

1. Control Center → **Controls** → toggle, giving a reason. Or call the API:
   `PUT /api/control/flags/kill_switch` with body `{"enabled": true, "reason": "<why>"}`, using a bearer token for a control role.
2. Confirm that the Health page shows the flag, and that the audit log has `flag.kill_switch.set` with your staff id.
3. Tell the bed management desk that turnover is now manual.

## Turn off

1. Fix the root cause. Check **Connectors** health and the read-back match rate.
2. Review the open exceptions raised while the flag was on. Resolve or hand over each one.
3. Toggle off. Watch the first few cases end to end (Cases → case detail → evidence timeline).

A new environment starts with the kill switch **ON**: the templates set `CAREFLOW_KILL_SWITCH_DEFAULT=true`, which seeds the flag only when it does not exist yet. If the row is ever missing, the gateway treats the kill switch as ON.

The flags live in PostgreSQL (`system_flags`), so all replicas see a change on their next check (gateway: every action; worker: every loop round). If the database is unreachable, the system already fails closed: no actions can be authorized.
