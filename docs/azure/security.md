# Security and threat model (Azure)

Scope: HealthFlow on Azure as defined in [`infra/`](../../infra). The method is STRIDE per trust boundary. **Synthetic data only.** These controls are designed to hold if real data were ever introduced, but this system is not approved for real data.

## Trust boundaries

1. Browser to frontend (internet)
2. Frontend to backend (VNet internal ingress)
3. Hospital integration to backend (`POST /events`, VNet only)
4. Worker to Service Bus, PostgreSQL, Azure OpenAI and the hospital APIs
5. LLM output back into the agent loop
6. CI/CD (GitHub) to Azure

## Threats and controls

| # | Threat (STRIDE) | Control | Where |
|---|---|---|---|
| T0 | Endpoint added without auth | A test sweeps every API operation and requires 401 without a token, apart from a reviewed allowlist | `tests/test_route_auth.py` |
| T1 | **S**poofed user or role escalation | Entra RS256 JWT; `aud`, `iss`, `exp` and signature checked against JWKS; roles only from the `roles` claim mapped through a fixed allowlist; *Assignment required* on the enterprise app | `backend/app/auth.py`, `infra/entra/` |
| T2 | App-only token used to drive the UI | `idtyp=app` tokens rejected for user endpoints | `auth.py` |
| T3 | Forged or flooded events from the internet | `/api/events` returns 403 at the public proxy. The backend has no public ingress. Ingest needs the `Events.Write` app role. | `frontend/nginx/`, `containerapps.bicep` |
| T4 | **T**ampering with the audit trail | Hash-chained `audit_log`; DB triggers block UPDATE and DELETE; the runtime role has the UPDATE, DELETE and TRUNCATE privileges revoked; the resource-group delete lock in prod | `setup_db.py`, migration 0001, `main.bicep` |
| T5 | Duplicate or replayed event causes a second work order | Inbox unique `event_id`; broker duplicate detection; reconcile against authoritative state; idempotency keys on writes; supervised dead-letter replay goes through the same reconciliation; randomized soak in the demo gate | Phase 2, `queue/servicebus.py`, `dead_letters.py`, `tests/soak.py` |
| T6 | False "bed ready" | Gateway hard rule: no ready status without inspection sign-off; read-back verification. KPI `false_ready_updates` must be 0. | `gateway.py` |
| T7 | Prompt injection through event text | All external text treated as untrusted; LLM output validated by Pydantic; the model proposes, the policy gateway authorizes, and clinical requests are routed to staff | `agents/`, `gateway.py` |
| T8 | **I**nformation disclosure in logs and telemetry | Redacting logger; no OTel log export; no request-body capture; PostgreSQL logs connections, not statements; the synthetic-data guard on stored raw bodies | `telemetry.py`, `postgres.bicep` |
| T9 | Stolen credentials | None exist. Managed identities everywhere; `disableLocalAuth` on Service Bus and OpenAI; Postgres password auth disabled; no ACR admin; GitHub uses OIDC | all modules |
| T10 | Unsafe configuration shipped to prod (demo mode, dev auth, SQLite, API keys) | `hardening.enforce()` refuses to start | `backend/app/hardening.py` |
| T11 | **D**enial of service or runaway automation | Kill switch and queue pause; bounded retries; max delivery count, then the DLQ; KEDA max replicas; Container Apps HTTP scaling limits | `flags.py`, `servicebus.bicep` |
| T12 | **E**levation through the pipeline | Deploy runs only by manual dispatch with required reviewers on the GitHub Environment; `what-if` shown before apply; CI has `contents: read` only | `.github/workflows/` |
| T13 | Silent model change alters behaviour | Model version pinned, `NoAutoUpgrade`; changing it is a reviewed parameter change | `openai.bicep` |

## Known gaps and accepted risks (before any real-data use)

- **Registry public network access** is enabled so GitHub-hosted runners can push. Mitigation: no admin user, Entra-only push. Moving to a private registry needs self-hosted runners.
- **Dev environment** uses public PaaS endpoints. Auth is Entra-only, but the network perimeter is weaker than in prod.
- **No WAF** in front of the frontend. Add Front Door Premium with WAF before exposing the frontend beyond the hospital network.
- **CSP** allows `connect-src` and `frame-src` only to `login.microsoftonline.com` (MSAL token and silent-renew calls). Sovereign clouds need their own login host added.
- Penetration test, DPIA and clinical safety case (DCB0129/0160 or local equivalent) are out of scope for this MVP.
