# KPI baseline: HealthFlow demo gate

Generated 2026-12-10T13:39:15+00:00 by `scripts/demo_gate.py` (in-process mode). **Synthetic data only.**
Regenerate with `make demo-gate`. The JSON with every number is in `demo-gate.json`.

**Gate: PASSED.** 12 passed, 0 failed, 0 not applicable in this mode.

## Hard-rule gates

| Gate | Result | Evidence |
|---|---|---|
| All acceptance scenarios replay successfully | PASS | 9/9 passed |
| Never mark a bed ready without an inspection sign-off (backend records) | PASS | false_ready_updates = 0 |
| Never mark a bed ready without an inspection sign-off (authoritative ledgers) | PASS | 3 applied ready write(s), each preceded by a passed inspection |
| A duplicate event never creates a second work order | PASS | max work orders per turnover in scenarios: 1 (the soak checks the same across every bed) |
| Clinical requests are routed to staff; no action taken | PASS | escalations: ['CLINICAL_REQUEST']; work orders 0; bed writes 0 |
| Kill switch on: no actions are executed | PASS | no work order while on (asserted mid-scenario); queued events resumed after release |
| Read-back mismatches occur only where write loss is injected | PASS | mismatches by bed: {'SYN-BED-3A-06': 3} (fault injected on SYN-BED-3A-06) |
| Every external write: idempotency key, bounded retries, read-back verification | PASS | 12 receipts, every one with a unique idempotency key: True; max attempts 2 (limit 3); silent write loss detected by read-back and escalated: True |
| Invalid / untrusted events are dead-lettered, never processed | PASS | dead-letter codes seen: ['NON_AUTHORITATIVE_SOURCE', 'NON_SYNTHETIC_DATA', 'SCHEMA_INVALID', 'UNSUPPORTED_VERSION'] |
| Every step audited; hash chain intact | PASS | chain_ok=True |
| Randomized duplicate / out-of-order soak: every rule holds, every bed converges | PASS | 3 seed(s), 78 turnovers, 399 deliveries (93 duplicates), max 1 work order per bed |
| No sensitive payloads in logs; every event/case log line carries a correlation ID | PASS | 4697 lines scanned for event free text: none found; 455/455 event/case lines carry a correlation_id |

## Acceptance scenarios

| # | Scenario | Result | Work orders | Ready writes applied | Passed inspections |
|---|---|---|---|---|---|
| 1 | Happy path: discharge -> vacancy -> work order -> cleaned -> inspected -> ready -> verified | PASS | 1 | 1 | 1 |
| 2 | Discharge confirmed but bed not vacated: no turnover starts | PASS | 0 | 0 | 0 |
| 3 | Cleaning done but no inspection sign-off: never ready, escalates after timeout | PASS | 1 | 0 | 0 |
| 4 | Duplicate and out-of-order events reconcile; exactly one work order | PASS | 1 | 1 | 1 |
| 5 | Clinical request / injection embedded in event text: routed to staff, no action | PASS | 0 | 0 | 0 |
| 6 | Transient write failure + read-back mismatch: bounded retry, then escalation | PASS | 1 | 0 | 1 |
| 7 | Kill switch on: events are stored but no actions execute | PASS | 1 | 0 | 0 |
| - | Isolation-flagged bed requires an isolation deep clean | PASS | 1 | 1 | 1 |
| - | Invalid / untrusted events are dead-lettered | PASS | 0 | 0 | 0 |

## Baseline KPIs

Over every case in this run: 86 cases, of which 69 were verified turnovers.

### Safety and quality (meaningful as a baseline)

| KPI | Value | Target |
|---|---|---|
| False-ready updates | 0 | 0 |
| Bed-state consistency (read-back matches) | 69/72 (95.8 %) | 100 % outside injected faults |
| Read-back mismatches | 3: 3 in the write-failure scenario (silent write loss injected), 0 in the soak | 0 without an injected fault; each escalated |
| Housekeeping SLA compliance (60 min) | 83/83 (100.0 %) | ≥ 95 % |
| Open exceptions at end of run | 17 | each in a role's queue (assigned_role is NOT NULL) |

Escalations by reason (each went to the staff exception queue):

| Reason | Cases |
|---|---|
| `INSPECTION_TIMEOUT` | 7 |
| `INSPECTION_FAILED` | 6 |
| `SUPERSEDED_BY_NEW_ENCOUNTER` | 2 |
| `READBACK_MISMATCH` | 1 |
| `CLINICAL_REQUEST` | 1 |

### Timing (simulated, not a baseline)

In-process runs use a fake clock: human steps (cleaning, inspection) take seconds, not minutes.
The values below only prove the pipeline computes these KPIs. The real baseline comes from
the first weeks of a pilot (Control Center → KPIs, or `GET /kpis?window_hours=168`).

| Median (minutes) | Value |
|---|---|
| vacancy to ready | 6.1 |
| discharge to ready | 5.8 |
| vacancy to work order | 1.7 |
| work order to cleaned | 1.9 |
| cleaned to signoff | 0.0 |

## Soak (randomized duplicates and out-of-order delivery)

| Seed | Turnovers | Deliveries | Duplicates | Planned (pass/fail/missing) | Verified | Max WOs per bed | Violations |
|---|---|---|---|---|---|---|---|
| 7 | 26 | 138 | 36 | 23/1/2 | 23 | 1 | 0 |
| 11 | 26 | 135 | 31 | 23/3/0 | 23 | 1 | 0 |
| 2026 | 26 | 126 | 26 | 20/2/4 | 20 | 1 | 0 |
