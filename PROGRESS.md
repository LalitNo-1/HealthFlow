# PROGRESS — CareFlow AI / HealthFlow

| Phase | Status |
|---|---|
| 1 Foundation | ✅ complete (2026-12-10) |
| 2 Working loop | ✅ complete (2026-12-10) |
| 3 Control Center | ✅ complete (2026-12-10). Docker image not yet verified |
| 4 Azure hardening | ✅ templates and docs complete (2026-12-10). **Not deployed.** Bicep compiled and linted |
| 5 Demo gate | ✅ complete (2026-12-10). Gate passes in-process and live. Awaiting review |

---

## Phase 5 — Demo gate (2026-12-10)

### Delivered
- **Scenario replay script** (`scripts/demo_gate.py`, `make demo-gate`, `make demo-gate-live`): replays all 9 scenarios, then evaluates **12 gates**:
  - Zero false-ready, checked **twice**: from the backend's records, and from the mock systems' authoritative ledgers. The Staff Portal now keeps an inspection ledger (`/admin/inspections`); every applied `ready` write must follow a passed inspection.
  - No duplicate work orders.
  - Clinical requests routed with zero writes.
  - Kill switch honoured.
  - Unique idempotency keys, bounded retries and read-back.
  - Read-back mismatches only where write loss is injected.
  - Invalid events dead-lettered.
  - Audit chain intact.
  - Randomized soak.
  - Log scan: no event free text; every event/case line carries a correlation id.

  The script runs in-process (no servers, deterministic, also in CI) or live (`--log-files` scans the services' logs). The exit code fails the build.
- **Randomized soak** (`backend/tests/soak.py`): every seeded bed turned over at once, with shuffled delivery (vacancy before discharge, sign-off before cleaning), random exact duplicates, and passed, failed or missing inspections. It checks safety and liveness (every bed ends in the right state). Three seeds run in pytest and in the gate, and a mutation test proves the checks catch a planted false-ready write.
- **KPI baseline report** (`reports/kpi-baseline.md` + `demo-gate.json`):
  - Safety and quality KPIs over 86 cases: false-ready 0; read-back 69/72, where all 3 mismatches come from the injected fault; housekeeping SLA 100 %; escalation mix.
  - Timing medians are labelled **simulated** (fake clock). The real baseline needs pilot data.
- **Security review checklist** (`docs/security-review.md`): each control, its status and its evidence; findings fixed; known gaps.
- **DEMO.md**: a 15-minute walkthrough with a talk track per scenario, reset steps and on-stage troubleshooting.
- **`make demo-local`** (`scripts/run_local_demo.sh`): the full stack as host processes on SQLite, no Docker.
- **Supervised dead-letter replay/discard**:
  - Endpoints: `GET /dead-letters`, `POST /dead-letters/{id}/replay`, `POST /dead-letters/{id}/discard`. Control roles only, with a required reason that is synthetic-guarded, a conditional update and an audit entry.
  - Replay only for worker-side failures. It re-queues the inbox row; the Service Bus relay uses a distinct message id per replay. It is reconciled like any delivery: it can never create a second work order, and it is held for staff when they already own the bed.
  - UI panel on the Health page. Migration `0005`.
- **Budget alerts** (missed in Phase 4): `infra/modules/budget.bicep` (actual 50/80/100 %, forecast 100 %; created only when recipients are set) and `docs/azure/cost-and-budgets.md`.

### Found and fixed
- `GET /events/dead-letters` was **unauthenticated**. Replaced by a signed-in `/dead-letters`. New `test_route_auth.py` sweeps every API operation and requires 401 without a token, apart from a reviewed allowlist.
- The mock's "event emitted" log line, and ingest lines outside an HTTP request, had no correlation id. The event's own id is now logged.
- The test suite depended on the time of day: the mock used the wall clock, the backend a fake clock starting 08:00 UTC, and the KPI test failed after 08:00. In-process runs now share one clock (`mock_systems.state.set_clock`), and harness ingest validates against it.
- Phase 3 preview servers were still running stale code. They are stopped.

### Verification
- Tests: common 32, backend 145 (+9: dead-letter replay 4, soak 4, route-auth sweep 1), mock 24, frontend 10. Ruff (now including `scripts/`), tsc, vite build and Bicep are clean.
- `make demo-gate`: **GATE PASSED**, 12/12.
- `make demo-local` started cleanly, and `make demo-gate-live` against it passed 11/11 applicable gates, including the scan of the services' real log files. The soak is in-process only.
- Browser check on the live stack: the Health page's dead-letter panel lists the real rejected events; discard with a reason works and records the staff id.
- **Not verified:** Docker images and `make up` (Docker Desktop still unresponsive; CI builds the images); anything on Azure.

### Decisions / assumptions (Phase 5)
- The gate checks invariants from the authoritative side as well, so a bookkeeping bug in HealthFlow can't hide a violation.
- Timing KPIs from simulated runs are shown but explicitly **not** treated as a baseline.
- Dead-letter replay never takes a turnover back from staff (consistent with the Phase 3 rule: once escalated, staff own that encounter).
- Budget alerts notify only; nothing scales down or stops automatically.

### After the MVP (not started)
- Verify the Docker images and `make up` once Docker works; the first Azure `what-if` in a sandbox subscription.
- Entra app registrations and a real sign-in test; make the dependency audit blocking.
- WAF / Front Door; private registry with self-hosted runners.
- Pilot to collect the real timing baseline; DPIA, clinical safety case and penetration test before any real data.

---

## Phase 4 — Azure hardening (2026-12-10)

**Nothing was deployed.** These are templates, code paths and docs only.

### Delivered
- **Entra ID auth** (`app/auth.py`): RS256 JWT validation via JWKS (aud, iss v2, exp, signature); `roles` claim mapped through an allowlist (`HealthFlow.BedManager` … `.Viewer`); app-only tokens rejected for UI endpoints; `POST /events` needs the `HealthFlow.Events.Write` app role. `GET /auth/config` drives the frontend: dev personas, or MSAL (`@azure/msal-browser`, lazy-loaded) with "Sign in with Microsoft".
- **Service Bus** (`app/queue/servicebus.py`):
  - Transactional outbox: ingest writes the DB inbox and the relay publishes it, with `message_id = event_id` for broker duplicate detection.
  - Sessions keyed by bed id keep per-bed ordering.
  - The consumer is idempotent: it settles any message whose row is no longer ACCEPTED.
  - Deferral is done as a scheduled copy with a distinct id.
  - Dead-letter writes the DB first, then the broker. Migration `0004` adds `published_at`.
- **Production hardening**:
  - `app/hardening.py` startup guard. Outside `local` it refuses: dev auth, demo mode, SQLite, stored DB passwords, the DB-inbox queue, SQLite checkpoints, plain-http hospital URLs, and OpenAI API keys.
  - Postgres passwordless via Entra tokens: each new connection gets a fresh token, and the checkpointer uses a pool.
  - Connector calls carry a managed-identity bearer token (`app/tools/auth.py`).
  - Azure Monitor telemetry exports traces and metrics only, never log records or request bodies (`app/telemetry.py`).
  - `app/setup_db.py` migrate job runs Alembic, creates the checkpoint tables, creates the runtime DB role and applies least-privilege grants. The audit log gets INSERT and SELECT only, and the app role has no DDL.
  - The checkpointer no longer creates tables at runtime in Azure.
- **Frontend container**: the backend upstream is configurable (`BACKEND_UPSTREAM`, nginx template, SNI). Public `/api/events` returns 403. CSP allows only the Microsoft login host for MSAL.
- **Bicep** (`infra/main.bicep` + 10 modules, `main.dev.bicepparam`, `main.prod.bicepparam`):
  - VNet with subnets.
  - Container Apps environment: public frontend, internal backend, worker scaled by KEDA on Service Bus via managed identity, manual migrate job.
  - PostgreSQL 16 Flexible: Entra-only, private, TLS; prod adds HA, geo backup and 35-day retention.
  - Service Bus: sessions, duplicate detection, DLQ, local auth off; prod is Premium with a private endpoint.
  - Azure OpenAI: keyless, pinned model.
  - Key Vault (RBAC, purge protection), ACR (no admin), Log Analytics and App Insights.
  - Three user-assigned identities with scoped RBAC.
  - Diagnostic settings everywhere; prod delete lock; kill switch ON at first start.
  - Staged rollout flags `deployJob` / `deployApps`.
- **Entra**: `infra/entra/app-roles.json` (6 roles) and a setup guide for the API and SPA registrations and event publishers.
- **GitHub Actions**:
  - `ci.yml`: lint; common, backend, mock and frontend tests; Alembic up/down/up on real PostgreSQL; tsc, vitest, vite build; Bicep build and lint; image builds; advisory dependency audits.
  - `deploy.yml`: manual dispatch only, behind GitHub Environment reviewers. OIDC (no secrets), what-if, a three-stage rollout with a migration job in the middle, and a smoke test including the public-ingest 403. **Never run.**
- **Docs** (`docs/azure/`): architecture, STRIDE threat model with known gaps, deployment and rollback guide, runbooks (kill switch, dead letters, incident).

### Verification
- Tests: common 32, backend 136 (+33 this phase: Entra 15, Service Bus 7, hardening 11), mock 24, frontend 8. Ruff, tsc and vite build are clean.
- Workflow YAML parses. Every `CAREFLOW_*` variable in the Bicep is cross-checked against `Settings`.
- **Bicep:** compiled and linted with Bicep CLI 0.49.2. `main.bicep`, all 10 modules, and the dev and prod parameter files are clean: no errors or warnings. One property the registry API doesn't support (`anonymousPullEnabled`) was removed; anonymous pull is off by default.
- **Not verified:**
  - Docker images: Docker Desktop is unresponsive on this machine.
  - Anything against a real Azure tenant: the Entra flow was tested with a locally signed RSA key and fake JWKS; Service Bus with a fake broker.

### Decisions / assumptions (Phase 4)
- Outbox relay rather than publishing from the request: an event is never acknowledged unless it is durably stored, and the DB stays the source of truth.
- The backend has no public ingress. Integrations call it inside the VNet, and the public UI proxy blocks ingest.
- Separate migrate identity: the runtime identity cannot alter the schema or the audit log.
- Kill switch defaults ON in new Azure environments; operators turn it off after a dry run.
- Mock systems are not deployed to Azure. `hospitalSystemsBaseUrl` points at a real or staging integration.
- Container Apps API `2025-01-01`, needed for KEDA scale rules with managed identity. Confirmed by the Bicep type check.

### Known limitations
- No WAF or Front Door; the registry is public (Entra-only) for GitHub-hosted runners.
- Not validated: Docker images, any live Azure deploy (`what-if` needs a subscription).

### Next: Phase 5 plan (demo gate)
- An end-to-end demo script over all scenarios, with acceptance criteria checked automatically: zero false-ready updates, no duplicate work orders, every clinical request routed to staff, read-back match 100 %, kill switch honoured.
- A scenario soak (randomized duplicate and out-of-order events).
- Docker compose verified.
- Supervised DLQ replay, and a short demo walkthrough doc.

---

## Phase 3 — Control Center (2026-12-10)

### Delivered
- **Frontend** (`frontend/`): React 18 + TypeScript, Vite, React Router, TanStack Query, plain CSS
  (light + dark). Pages: cases queue, case detail (milestones, evidence timeline separating source
  facts / model hypotheses / policy decisions, receipts, read-backs, exceptions, audit), approvals,
  exceptions, KPIs, system health, controls, demo replay. Status is always shown with an icon and
  a label, never colour alone; charts are single-series bars with direct labels, tooltips and a
  table view. Synthetic-data banner on every page; kill switch / queue pause banners.
- **Auth** (`app/auth.py`, `app/api/auth.py`): local-only dev sign-in for 5 synthetic personas,
  HMAC-signed bearer tokens (stdlib), roles from a server-side table. All read and control APIs
  require sign-in; `POST /events` stays machine-to-machine. Flag changes are audited as the
  signed-in user (the body's `updated_by` is now ignored).
- **Exceptions API**: acknowledge / resolve, only by the assigned role (`ops_admin` cannot
  resolve). Conditional updates guard against races. Resolution codes are allowlisted; notes are
  run through the synthetic-data guard and never written to logs or the audit log.
- **Ops APIs** (`app/api/ops.py`): `/approvals` (read-only, countdown), `/kpis` (medians, SLA,
  read-back match, measured false-ready count), `/connectors` (mock health, worker heartbeat,
  queue depth/age, dead letters), `/demo/*` (proxy to the mock scenario runner; demo mode only;
  control roles only).
- **Worker heartbeat** (`service_heartbeats`, migration `0003`, which also adds exception
  acknowledgement/resolution columns).
- **Mock systems**: `/admin/scenarios` runs a `careflow-sim` scenario in-process with live
  per-step progress, one run at a time. The runner signs in to the backend by itself.
- **Compose**: `frontend` service (multi-stage node → nginx-unprivileged; nginx proxies `/api`
  to the backend, sets security headers and a CSP). Backend gets auth/demo env; mocks get the
  runner URLs.

### Verification
- **166 tests passing**: common 32, backend 103, mock systems 24, frontend 7 (vitest + Testing
  Library), plus `tsc` typecheck and a production `vite build`.
  - `tests/test_control_center_api.py` (22): sign-in required everywhere, forged/expired tokens,
    role-scoped exception actions, synthetic-only notes, resolve semantics and audit (note never
    logged), approvals, KPIs, connector health incl. outages, demo proxy and role checks, UTC timestamps.
- **In the browser** (backend + worker + mocks on the host with SQLite, Vite dev server): replayed
  happy path, missing inspection, clinical request and write failure from the Demo page (all
  passed); checked the cases queue, case detail, exception resolve as clinical staff (a note with
  a phone number was rejected; a clean one was accepted), KPIs, health, and the kill switch on/off as ops admin.
- Found and fixed:
  1. Tokens issued with `now=0` were treated as "no time given" (a falsy-zero bug).
  2. SQLite timestamps reached the browser without a timezone and showed as hours off; the API
     now always emits explicit UTC.
- **Not verified:** the `frontend` Docker image and the full `docker compose` stack. Docker
  Desktop stopped responding after the disk filled up mid-phase.

### Decisions / assumptions (Phase 3)
1. The Control Center cannot approve inspection sign-offs. The approvals screen is read-only,
   because the only valid evidence is a Staff Portal sign-off.
2. Resolving an exception records a decision and closes it. It never changes a bed or a work
   order, and that encounter's turnover stays manual (re-sent events are ignored as already
   handled). The next patient in the bed is automated as normal.
3. `ops_admin` can stop the system but not resolve exceptions (separation of duties).
4. Dev sign-in has no passwords by design: personas are synthetic and it only runs locally
   (`CAREFLOW_AUTH_MODE=dev`). Tokens live in `sessionStorage`.
5. Polling (3–5 s) instead of websockets. That is enough for a local operations view; Phase 4 can add SignalR/SSE.

### Known limitations
- `auth_mode=entra` is a stub until Phase 4. Event ingest is unauthenticated (Phase 4: Service
  Bus + managed identity).
- KPI medians from scripted scenarios are ~0 s because simulated events arrive back to back.
- The scenario runner's run history lives in memory in the mock service (lost on restart).

---

## Phase 2 — Working loop (2026-12-10)

### Delivered
- **Worker** (`app/worker.py`, compose service `worker`): consumes the inbox and runs one LangGraph
  per case. It does nothing while the kill switch or queue pause is on (events stay queued). It
  sweeps timeouts (inspection approval and housekeeping SLA) and redelivers failures a bounded
  number of times before dead-lettering and escalating. Permanent 4xx errors are not retried.
- **Queue abstraction** (`app/queue/`): `DbInboxQueue` (default; uses `SKIP LOCKED` on Postgres),
  `InMemoryQueue`, and a `ServiceBusQueue` stub with the SDK mapping documented.
- **Reconciliation** (`app/reconcile.py`): duplicates, stale vacancies, already-handled encounters,
  and orphan cleaning/inspection events are ignored with a reason. Events for a bed under staff
  review are *held*. A stale open case is superseded when the EHR confirms a newer encounter.
- **LangGraph**: deterministic supervisor plus Intake & Validation, Bed & Resource, Housekeeping,
  and Safety & Verifier agents, plus an escalation node. Checkpoints are persisted (Postgres in
  compose, SQLite locally/tests). A crash mid-graph resumes from the checkpoint after a restart.
- **Policy gateway** (`app/gateway.py`): allowlist, kill switch, safety flag, state preconditions,
  sign-off evidence (staff_portal, matching work order, checklist passed), authoritative work-order
  completion, and the minimum cleaning standard. The sign-off check runs again before every bed write.
- **Executor**: deterministic idempotency keys, a durable receipt before the side effect, bounded
  transient retries with the same key, and read-back verification with bounded attempts.
- **Typed tools** (`app/tools/`): named read/write methods only, Pydantic inputs and outputs, and
  external responses validated. The bed status tool can only write `ready`.
- **LLM** (`app/llm/`): `LLMClient` interface, deterministic `FakeLLM` (default), and an Azure OpenAI
  adapter (key or managed identity). Strict schemas; output that fails validation is discarded.
  The LLM only classifies notes and proposes plans.
- **Safety screen** (`app/safety.py`): deterministic clinical-request and prompt-injection
  detection on all free text. The LLM can only add caution.
- **State machine** (`app/state_machine.py`) with audited transitions. Migration `0002` adds stage,
  plan, work-order reference, KPI milestone timestamps, and inbox delivery bookkeeping.
- **Case APIs**: `GET /cases`, `GET /cases/{id}` (evidence by kind, receipts, verifications,
  approvals, exceptions, audit), `GET /exceptions`.
- **Simulator**: scenarios now check backend case state and escalation reason, resolve encounters
  at runtime, and include a `pump` hook for in-process end-to-end tests. Mock encounter and work-order
  IDs change on every reset, so demo replays are new turnovers.

### Verification
- **135 tests passing** (common 32, backend 80, mock systems 23):
  - `tests/test_acceptance.py`: the 7 acceptance scenarios plus 9 extras (wrong inspector, failed
    inspection, isolation, SLA breach, demo replay, superseded case, injection-only, persistent write failure).
  - `tests/test_gateway_and_safety.py`: no ready without sign-off, forged sign-off source, allowlist,
    weak cleaning, LLM garbage/schema violations/provider errors, and the "model can't clear the screen" rule.
  - `tests/test_resilience.py`: crash → restart → resume with no duplicate write, outage → dead-letter
    plus escalation, transient recovery, permanent errors not retried.
  - `tests/test_e2e_sim.py`: all 9 `careflow-sim` scenarios through the real runner, in-process, individually and back to back.
- **Live stack** (Postgres, real worker, PostgresSaver): `careflow-sim run all` passed 9/9 on three
  consecutive passes over the same database (27/27). Worker restart mid-session OK, audit chain verified,
  zero sensitive strings in backend/worker logs.
- Found and fixed during live runs:
  1. Permanent 404s were being retried like transient errors.
  2. A stale open case could block a bed forever once the real world moved on. It is now superseded,
     but only when the EHR confirms the newer encounter.

### Decisions / assumptions (Phase 2)
1. A turnover needs BOTH a confirmed discharge (event or authoritative EHR read) AND a physical vacancy
   (Bed Mgmt `vacant_dirty`).
2. The supervisor is deterministic. The "agents" are specialist nodes; the LLM is used only inside
   Intake (notes) and Bed & Resource (plan).
3. Any clinical or instruction-like free text escalates the whole case. Later events for the same
   encounter are held until staff resolve the exception.
4. A failed inspection escalates (no automatic re-clean loop in the MVP).
5. An inspection that arrives before its cleaning event is deferred, with no retry penalty.
6. One worker processes events sequentially. Optimistic row versioning plus the one-open-case index
   guard against concurrent workers; per-bed ordering under scale-out will use Service Bus sessions (Phase 4).
7. Compose ships demo timeouts (15 s inspection, 600 s SLA). App defaults are 1800 s and 3600 s.

### Known limitations
- Still **no auth** (Phase 3 roles, Phase 4 Entra ID). Exceptions can't be acknowledged or resolved via API yet (Phase 3).
- There is no backend "demo reset". Replays work because the mocks issue new encounters, and stale cases
  get superseded, but old escalated cases stay visible.
- Audit details are redacted by key name. The free text itself is never written to audit/logs, only category names.

---

## Phase 1 — Foundation (2026-12-10)

### Delivered
- **Repo structure**: `common/` (shared contracts), `backend/`, `mock_systems/`, root compose + Makefile.
- **Event envelope + validator** (`careflow_common.events`): typed per-event payloads (`extra=forbid`),
  `SYN-` ID patterns, schema-version gate, one authoritative source per event type, future-timestamp check,
  entity/payload consistency, synthetic-data guard on all strings. Errors never echo raw values.
- **DB schema + Alembic migration 0001**: 10 tables (see README). Migration is checked against the ORM
  in tests (`compare_metadata` = no drift) and was verified on PostgreSQL 16 via compose.
  - Partial unique index: max one open case per bed (DB backstop against duplicate turnovers).
  - `audit_log` is append-only (trigger on Postgres and SQLite) and hash-chained (`/control/audit/verify`).
  - `system_flags` seeded: `kill_switch=false`, `queue_paused=false`. A missing kill switch reads as ON.
- **Ingest** `POST /events`: validates, stores idempotently by `event_id`, dead-letters invalid events,
  returns 409 on `event_id` reuse with different content, enforces a 16 KB body limit, audits every outcome.
- **Ops controls**: `GET/PUT /control/flags/{key}` (audited; actor must be a `SYN-STAFF-` id).
- **Logging**: JSON with correlation IDs (header `x-correlation-id` propagated/generated); payload/notes
  keys redacted at any depth; exceptions log type only.
- **Mock systems** service: Sandbox EHR, Bed Management, Housekeeping (+ roster), Staff Portal,
  Resources (equipment, porters), Admin (reset, fault injection, bed-write history, connector health).
  Writes require `Idempotency-Key`. Same key returns the same result; same key with a different body returns 422.
- **careflow-sim** CLI: `list`, `run <scenario|all> [--dry-run] [--record]`, `emit`, `generate`, `replay`.
  9 scenarios = the 7 acceptance scenarios + `isolation_bed` + `invalid_events`.

### Verification
- `make test`: **84 tests passing** (common 32, backend 29 incl. 3 in-process end-to-end, mock systems 23).
- Docker: `docker compose up --build` → migrate (Postgres) → backend + mocks healthy.
  `careflow-sim run invalid_events` and `run discharge_without_vacancy` pass against the live stack.
  Confirmed on Postgres: audit UPDATE/DELETE blocked, duplicate open case rejected by the index, PHI
  dead letter stored with `raw_body IS NULL`, and replaying a 72-event generated stream twice stores it once.
- Fixed during verification: JSON columns stored Python `None` as JSON `null` on Postgres. Now SQL `NULL`,
  with a regression test.

### Decisions / assumptions
1. Mock systems are the source of truth for bed status, roster and resources. HealthFlow stores evidence and receipts only.
2. Ingest always stores valid events, even with the kill switch on (nothing is dropped). The kill switch
   blocks *actions* (enforced by the Phase 2 policy gateway); `queue_paused` stops consumption.
3. A discharge does **not** vacate a bed in the mocks. Only Bed Management's `vacate` does (scenario 2).
4. The mock housekeeping API is deliberately permissive (it would create duplicate work orders if asked with
   different keys), so tests can prove HealthFlow itself prevents duplicates.
5. Synthetic guard is a tripwire (SSN/phone/email/MRN/long digit runs). False positives are dead-lettered for review.
6. Docker images: Python 3.12. Local venv: Python 3.13. Host ports are configurable (`*_HOST_PORT`).

### Known limitations (planned)
- **No auth yet** on backend/mocks. Ports are bound to 127.0.0.1. Role-scoped access comes in Phase 3, Entra ID in Phase 4.
- Audit hash-chain writes serialize on a Postgres advisory lock. That's fine at MVP scale; revisit for throughput.
- Migrations run as a one-shot compose `migrate` service. In Azure this becomes a Container Apps job (Phase 4).
- Backend state reset for demos (`/admin/reset` only resets mocks) is a Phase 5 item.
- Generated streams (`careflow-sim generate`) reference placeholder work orders. They exercise ingest and
  reconciliation, not the live loop.

### Next: Phase 4 plan
Azure hardening, templates and docs only (no deployment): Bicep for Container Apps (backend,
worker, mocks, frontend), PostgreSQL Flexible Server, Service Bus (sessions per bed) behind the
queue interface, Key Vault, managed identities, Azure OpenAI, Log Analytics / App Insights;
Entra ID sign-in replacing dev personas; GitHub Actions CI (tests, lint, image builds, Bicep
what-if); threat model and runbooks.
