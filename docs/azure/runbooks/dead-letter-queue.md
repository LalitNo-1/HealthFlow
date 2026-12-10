# Runbook: dead letters

There are two places an event can end up:

| Where | Why | Look at |
|---|---|---|
| `dead_letters` table (Control Center → **Health**, queue panel) | The worker rejected it: schema or synthetic-data guard failure, unknown bed, or a non-retryable error | `reason_code`, `issues`. `raw_body` is present only if it passed the synthetic-data guard. |
| Service Bus queue's DLQ (`healthflow-events/$DeadLetterQueue`) | Delivery count exceeded (10) or TTL expired, e.g. the worker crashed repeatedly on the message | Portal → Service Bus Explorer (peek only) |

The worker dead-letters on both sides together: DB first, then the broker. So a DLQ message normally has a matching `dead_letters` row and an `event.dead_lettered` audit entry with the same correlation id.

## Triage

1. Find the correlation id. Search Log Analytics: `ContainerAppConsoleLogs_CL | where Log_s has "<correlation_id>"`.
2. Classify the cause:
   - **Bad input** (validation or synthetic guard): reject it. Tell the source system's owner. Do not replay.
   - **Transient** (connector down, DB failover): fix the dependency, then replay.
   - **Bug**: raise a fix. Keep the kill switch ON if writes could be affected.

## Replay or discard (supervised, in the Control Center)

**Health → Dead letters.** You need the Bed manager or Ops admin role, and every action needs a reason. The reason is checked for real-looking personal data, kept on the dead-letter row, and recorded in the audit log as `dead_letter.replay` / `dead_letter.discard` with your staff id. The audit log records that a reason exists, not its text.

| Stage shown | What it means | Action |
|---|---|---|
| **Ingest** | Rejected before it entered the inbox: schema, wrong source, non-synthetic data | **Discard** only. Get the source system fixed; it re-sends with a new `event_id`. |
| **Worker** | Accepted, but the worker gave up (e.g. a connector outage exhausted the delivery budget) | Fix the cause, then **Replay** |

What a replay does:

- It puts the original inbox row back in the queue: status ACCEPTED, delivery count 0, `replay_count + 1`.
- With Service Bus, the relay republishes it as message `{event_id}~replay~{n}`, so duplicate detection cannot swallow it.
- It is reconciled against authoritative state **like any delivery**: it can never create a second work order.
- If the case already escalated (staff own the bed), the replay is **held for staff**. The panel shows *Replay: ignored: Bed held for staff*. Finish that turnover by hand from the exception.
- One replay per dead letter. A second click, or a second operator, gets "already handled".

**Do not** resubmit Service Bus DLQ messages straight to the queue. The consumer is idempotent: the inbox row is no longer ACCEPTED, so the message would just be completed and nothing would happen. Use the Control Center.

API equivalent: `POST /api/dead-letters/{id}/replay` or `/discard`, with body `{"reason": "..."}`.

## Purge

Only after triage. Use Service Bus Explorer → receive and delete. Never purge `dead_letters` rows: they are part of the evidence trail.
