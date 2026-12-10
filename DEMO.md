# HealthFlow demo walkthrough

About 15 minutes. Everything is synthetic: every id starts with `SYN-`, and the system refuses anything that looks like real data.

> **The one idea to land:** *the model proposes; deterministic controls authorize.* The AI reads events and plans. It never decides on its own that a bed is ready. The policy gateway, the inspection sign-off and the read-back check do that.

## 0. Before the audience arrives (2 minutes)

```bash
make venv
```

```bash
make frontend-install
```

```bash
make demo-gate
```

The gate replays every scenario and the randomized soak in-process. It checks each hard rule from two sides: HealthFlow's own records, and the hospital systems' ledgers. It must print `GATE PASSED`. The evidence is in [reports/kpi-baseline.md](reports/kpi-baseline.md); keep it open in a tab.

Start the stack. Either way works:

```bash
make demo-local
```

`make demo-local` runs on this machine with no Docker. Alternatively, `make up` uses Docker Compose, and the UI is then on :8080 instead of :5173.

Open http://localhost:5173 and sign in as **Demo Bed Manager** (`SYN-STAFF-901`).

## 1. The problem (1 minute)

A bed sits empty and dirty for hours after a patient leaves. Discharge, cleaning, inspection and the bed board are four systems that don't talk to each other, so people chase each other by phone. HealthFlow closes that loop from events, and stops at the one step that needs a human: **inspection sign-off**.

## 2. Happy path (3 minutes): acceptance scenario 1

**Demo** page → **Happy path** → **Run**. Narrate the steps as they turn green:

1. The EHR confirms discharge, and Bed Management confirms the bed is physically empty.
2. HealthFlow validates both events (schema, source, synthetic-data guard) and opens a case.
3. It checks the bed's restrictions, then creates **one** housekeeping work order.
4. The housekeeper completes cleaning. The case now **waits** for inspection.
5. An inspector signs off in the Staff Portal. Only then does HealthFlow mark the bed `ready`.
6. It **reads the bed back** to prove the write landed.

Open the case (**Cases** → the bed) and show:

- **Evidence timeline**, in three visibly separate lanes:
  - *source facts* (what the hospital systems said);
  - *model hypotheses* (what the AI inferred, marked "not acted on directly");
  - *policy decisions* (what the gateway allowed).
- **Write receipts:** each external write carries an idempotency key and an attempt count.
- **Read-back:** expected vs observed bed status.
- **Audit trail:** every step, hash-chained (**Controls** → *Audit log integrity* → **Re-verify**).

## 3. Things going wrong (6 minutes)

Run each one from the **Demo** page. The point of each is what the system *refuses* to do.

| Scenario | Say | Show |
|---|---|---|
| **Missing inspection** (3) | "Cleaning done, nobody inspected. It will never guess." | The case waits on **Approvals** with a countdown, then escalates to the housekeeping supervisor. The bed never shows `ready`. |
| **Duplicate / out-of-order** (4) | "Vacancy arrives before discharge, twice, plus a re-send with a new id." | Exactly **one** work order. Exact re-sends are dropped at ingest as duplicates; the re-send with a new id is reconciled against the bed's real state. |
| **Clinical request** (5) | "Someone typed 'review their medication and lift isolation' into a discharge note, plus a prompt injection." | Zero actions. Escalated to **clinical staff** (sign in as `SYN-STAFF-903` to see it in *their* exception queue). No work order, no bed write. |
| **Write failure** (6) | "Bed Management claims success but silently drops the write." | Read-back catches the mismatch. Retries are bounded, then it escalates `READBACK_MISMATCH`. |
| **Kill switch** (7) | "Something looks wrong. Stop everything." | **Controls** → kill switch ON (a reason is required; it's audited as you). Events are still stored. Turn it off and the queued work resumes, with nothing lost. |
| Isolation bed | "Isolation is never bypassed." | The work order category is `isolation_deep_clean`. |
| Invalid events | "Untrusted input never gets in." | **Health** → *Dead letters*: wrong source, a phone-number-like string, an unknown schema version, a non-synthetic bed id. Each has a precise reason code, and the value itself is never shown. |

## 4. Operations (2 minutes)

- **Exceptions:** role-scoped. A bed manager can't resolve a clinical item, and the button isn't even shown.
- **Health → Dead letters:** an operator can replay what the *worker* gave up on (for example during a connector outage) or discard bad input, always with a reason. A replay can never create a second work order. If staff already own that bed, it is held for them and the screen says so.
- **KPIs:**
  - false-ready updates, which must be **0**;
  - read-back match rate;
  - housekeeping SLA;
  - vacancy → ready medians.

## 5. Proof, not promises (1 minute)

Open [reports/kpi-baseline.md](reports/kpi-baseline.md):

- 12 hard-rule gates passed, including the authoritative-ledger check that every `ready` write followed a passed inspection.
- A soak of 78 turnovers and 399 deliveries, 93 of them duplicates, delivered out of order: never a second work order, and every bed ended where it should.
- About 4,700 log lines scanned: no event free text, and every event line carries a correlation id.

Timing medians in that report are **simulated** (the fake clock compresses human steps). The real baseline comes from a pilot.

## 6. Where it goes next (30 seconds)

Azure templates are ready: Entra ID, Service Bus with per-bed ordering, managed identities, no stored secrets, and a startup guard that refuses unsafe configuration ([docs/azure/](docs/azure/architecture.md)). Nothing has been deployed. That, a security review sign-off and a DPIA come before any real data ([docs/security-review.md](docs/security-review.md)).

---

### Reset between runs

`make demo-local` starts from an empty database on every launch. With Docker: `make reset-db && make up`. The Demo page resets the mock hospital systems before each replay.

### If something goes wrong on stage

| Symptom | Fix |
|---|---|
| Demo page missing from the menu | The backend needs `CAREFLOW_DEMO_MODE=true` (both start methods set it). |
| A scenario run sticks on a step | **Health** → is the worker heartbeat green? Is the kill switch or queue pause on (**Controls**)? |
| "Port in use" from `make demo-local` | Stop the other process, or set `BACKEND_PORT` / `MOCK_PORT` / `FRONTEND_PORT`. |
| You need the evidence without the UI | `make demo-gate`. It needs no servers. |
