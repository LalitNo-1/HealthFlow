# Security review checklist (demo gate)

A short, evidence-based review at the end of Phase 5. Each line says how it is verified. "Gate" means `make demo-gate` checks it on every run, and CI runs the gate. Detailed threat model: [azure/security.md](azure/security.md).

Status: ✅ verified · ⚠️ known gap, accepted for a synthetic-data demo · ⏳ required before any real data.

## Hard rules

| # | Control | Status | Evidence |
|---|---|---|---|
| 1 | Synthetic data only: ingest rejects real-looking identifiers, phone numbers and so on; operator notes and dead-letter reasons are checked too | ✅ | `careflow_common/synthetic.py`; `test_ingest.py`; gate: invalid events dead-lettered as `NON_SYNTHETIC_DATA` |
| 2 | Never ready without inspection sign-off | ✅ | Gateway rule plus gate (backend records **and** the Staff Portal and Bed Management ledgers); soak; a mutation test proves the check catches a planted false-ready write |
| 3 | No clinical decisions; clinical requests routed to staff | ✅ | `safety.py` screen; gate: `CLINICAL_REQUEST` escalation with zero writes |
| 4 | Idempotency key, bounded retries and read-back on every write | ✅ | Gate: every receipt has a unique key, attempts within the limit, silent write loss caught by read-back |
| 5 | Duplicate or out-of-order events never create a second work order | ✅ | Gate plus soak (3 seeds, 78 turnovers, 93 duplicates); a dead-letter replay is reconciled the same way (`test_dead_letter_replay.py`) |
| 6 | LLM output validated by schema; external text untrusted | ✅ | `app/llm/` Pydantic validation; prompt-injection scenario |
| 7 | Kill switch and queue pause | ✅ | Gate scenario 7; fails closed if the flag row is missing; new Azure environments start with it ON |
| 8 | No sensitive payloads in logs; correlation ids | ✅ | Gate scans every log line in-process (about 4,700), and the services' logs in live mode, for event free text; every event/case line carries a correlation id |

## Access control

| Control | Status | Evidence |
|---|---|---|
| Every endpoint needs sign-in, apart from a reviewed allowlist (probes, sign-in config, dev-only login and ingest); control actions need a control role; exception actions need the assigned role | ✅ | `test_route_auth.py` sweeps every API operation; `test_control_center_api.py`, `test_dead_letter_replay.py` |
| Entra: signature, audience, issuer and expiry validated; roles only from the token; app-only tokens refused for the UI | ✅ | `test_entra_auth.py` (15 tests, locally signed keys) |
| Event ingest needs the `Events.Write` app role in Entra mode; blocked at the public proxy | ✅ | `require_event_publisher`; nginx `/api/events` returns 403; the deploy smoke test checks it |
| Dev sign-in, demo mode and dev secrets impossible outside `local` | ✅ | `hardening.py` startup guard; `test_hardening.py` |
| Real Entra tenant sign-in tested end to end | ⏳ | Needs app registrations ([infra/entra/README.md](../infra/entra/README.md)) |

## Data and secrets

| Control | Status | Evidence |
|---|---|---|
| No stored secrets: managed identities, Entra-only PostgreSQL, Service Bus and OpenAI with local auth disabled, GitHub OIDC | ✅ | Bicep (compiles and lints clean), `hardening.py` rejects API keys and DB passwords |
| Runtime DB role has least privilege: no DDL; the audit log is INSERT/SELECT only | ✅ | `setup_db.grant_statements`; tested, including identifier injection |
| Audit log append-only and hash-chained | ✅ | DB triggers; gate verifies the chain |
| Raw bodies of rejected events kept only if they passed the synthetic guard; never returned by the API | ✅ | `dead_letters.raw_body`; `test_ingest.py` |

## Found and fixed during Phases 4–5

| Finding | Fix |
|---|---|
| `GET /events/dead-letters` had **no authentication** (event ids, sources, reason codes) | Moved to `GET /dead-letters`, which requires sign-in; the old route is removed; `test_route_auth.py` now sweeps every operation so this can't recur |
| The frontend CSP would have blocked MSAL token calls in Entra mode | `connect-src` and `frame-src` allow only `login.microsoftonline.com` |
| Mock "event emitted" and ingest log lines lacked a correlation id outside an HTTP request | The event's own correlation id is logged explicitly |
| Test suite depended on the time of day (mock wall clock vs backend fake clock) | One shared clock in-process; harness ingest validates against it |

## Known gaps

| Gap | Status |
|---|---|
| No WAF / Front Door in front of the UI | ⚠️ add before exposing beyond the hospital network |
| Container registry reachable publicly (Entra-only push) for GitHub-hosted runners | ⚠️ |
| Container images not built locally (Docker unavailable on the build machine); CI builds them | ⚠️ |
| Dependency audit is advisory in CI | ⚠️ make it blocking before a pilot |
| Penetration test, DPIA, clinical safety case (e.g. DCB0129/0160), data-processing agreements | ⏳ |
| Live Azure deployment and its own what-if review | ⏳ |
