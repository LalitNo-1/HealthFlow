# Azure architecture

> Templates only. Nothing has been deployed. Source: [`infra/`](../../infra), [`.github/workflows/`](../../.github/workflows).

```
                         Internet (HTTPS)
                               │
                    ┌──────────▼──────────┐
 Entra ID ◄─MSAL────┤ ca-frontend (public) │  nginx: static UI + /api proxy; /api/events → 403
                    └──────────┬──────────┘
                               │ internal ingress (VNet)
 Hospital integ. ─Events.Write─►┌──────────────┐  JWT (RS256, aud/iss/roles) validated per request
 (managed identity, VNet)      │  ca-backend   │  POST /events → DB inbox (outbox row, same txn)
                               └──────┬───────┘
                                      │ relay (outbox → broker, message_id = event_id)
                               ┌──────▼───────┐   sessions = bed id (per-bed ordering)
                               │ Service Bus   │   duplicate detection 30 min, DLQ
                               │ healthflow-   │
                               │ events        │
                               └──────┬───────┘
                               ┌──────▼───────┐  LangGraph agents → policy gateway → idempotent
                               │  ca-worker    │  executor (read-back) → hospital APIs (MI token)
                               └──┬────┬───────┘
          Azure OpenAI (keyless) ◄┘    └► PostgreSQL Flexible (Entra-only, private subnet)
                                          cases · inbox · audit (hash chain) · checkpoints
```

## Components

| Resource | Purpose | Key settings |
|---|---|---|
| `ca-<p>-frontend` | Control Center UI and `/api` reverse proxy | The only public ingress. CSP and security headers. Event ingest blocked. |
| `ca-<p>-backend` | REST API, event ingest, outbox | Internal ingress only. Entra JWT auth. Liveness and readiness probes. |
| `ca-<p>-worker` | Agent loop, outbox relay, timeout sweeper | No ingress. KEDA scaling on queue depth. Minimum 1 replica, because the sweeper must run. |
| `job-<p>-migrate` | Alembic, checkpoint tables, DB grants | Manual trigger. Runs as the `migrate` identity, the only DDL-capable principal. |
| PostgreSQL Flexible 16 | System of record | Entra auth only (`passwordAuth: Disabled`). Delegated subnet, no public access. TLS required. Prod: zone-redundant HA, geo-redundant backup, 35 days of backups. |
| Service Bus | Event transport | Sessions, duplicate detection, max delivery 10, then the DLQ. `disableLocalAuth` (no SAS keys). Prod: Premium with a private endpoint. |
| Azure OpenAI | Extraction and planning model | `disableLocalAuth`. Pinned model version (`NoAutoUpgrade`). |
| Key Vault | App Insights connection string, future connector certificates | RBAC mode, purge protection. |
| Container Registry | Images | No admin user. Pulls via managed identity. |
| Log Analytics and App Insights | Logs, traces, metrics | Diagnostic settings on every data service. |

## Identities (no secrets anywhere)

| Identity | Holds | Cannot |
|---|---|---|
| `id-<p>-app` (backend and worker) | Service Bus Data Sender and Receiver on the one queue; Cognitive Services OpenAI User; Key Vault Secrets User; AcrPull; DB role with DML only | Change the schema; UPDATE, DELETE or TRUNCATE `audit_log`; manage any resource |
| `id-<p>-migrate` | PostgreSQL Entra administrator | Reach the queue, OpenAI or Key Vault |
| `id-<p>-web` | AcrPull | Anything else |
| GitHub OIDC app (deploy) | Contributor and User Access Administrator on the resource group, via environment approval | Run without a human starting it and a reviewer approving it |

## How the Phase 2 guarantees carry over to Azure

| Guarantee | Local | Azure |
|---|---|---|
| Duplicate event never creates a second work order | DB inbox unique `event_id`, reconcile against case state | The same, plus Service Bus duplicate detection (`message_id = event_id`) and an idempotent consumer that settles messages whose row is no longer ACCEPTED |
| Per-bed ordering | Single worker, inbox order | Service Bus **sessions** keyed by bed id. A deferred event is rescheduled with a distinct message id. |
| Kill switch and queue pause | `system_flags` table | The same table. Checked by the gateway before every write and by the worker before every receive. The relay still publishes, so nothing is lost. |
| No sensitive payloads in logs | Redacting JSON logger | The same logger to stdout, then Log Analytics. OTel exports traces and metrics only, never log records or request bodies. |
| Read-back verification | Executor | Unchanged. The connector calls carry a managed-identity token for `hospitalApiScope`. |

## Staged rollout

1. **Platform**: network, data, identities, registry (`deployJob=false deployApps=false`).
2. **Images** pushed. **Migrate job** created with the new tag and run to completion.
3. **Apps** updated to the new tag.

New code never runs against an old schema. Migrations must stay backward-compatible for one release, because the old revision runs until stage 3 completes.
