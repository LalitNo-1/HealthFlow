# Cost and budget alerts

> Templates only: nothing is deployed and nothing is costing money yet. Check prices for your region and agreement in the Azure pricing calculator; this page names the cost drivers, not prices.

## Budget alerts (in the templates)

`infra/modules/budget.bicep` creates a monthly **cost budget on the environment's resource group** when `budgetContactEmails` is set:

| Alert | Fires at |
|---|---|
| Actual spend | 50 %, 80 %, 100 % of `monthlyBudget` |
| Forecast spend | 100 % of `monthlyBudget` |

- Set `monthlyBudget` and `budgetContactEmails` in `infra/main.<env>.bicepparam`. Use a team distribution list, not a person.
- The defaults (300 dev, 1500 prod, in the billing currency) are **placeholders**. Set them from a pricing-calculator estimate, then adjust after the first full month.
- Optional `budgetActionGroupId` routes alerts to an action group (Teams, on-call).
- **Alerts notify; nothing auto-stops.** Switching bed-flow tooling off for cost is a human decision, made with the kill switch if needed.
- Budgets evaluate a few times a day, so they are a backstop, not real-time control.

## What drives cost

| Resource | Driver | Dev default | Prod default | Lever |
|---|---|---|---|---|
| PostgreSQL Flexible | vCores × hours, storage, HA standby, backup | Burstable B1ms, no HA | D2ds_v5, zone-redundant HA, geo backup | Biggest fixed cost in prod. Stop a dev server out of hours (`az postgres flexible-server stop`). |
| Container Apps | vCPU/memory-seconds of running replicas | Worker min 1, backend min 1 | Backend min 2, worker up to 5 | The worker must stay at ≥1 (timeout sweeper). Size replicas from KPI load. |
| Service Bus | Standard: operations; Premium: messaging units per hour | Standard | Premium (private endpoints) | Premium is mainly for private networking. |
| Azure OpenAI | Tokens | Small capacity | 30 K TPM | FakeLLM in dev for most work; the model only extracts and plans, so prompts stay short. |
| Log Analytics | GB ingested, retention | 30 days | 90 days | Logs are already lean (no payloads). Add a daily cap in dev if needed. |
| Private endpoints, DNS | Per endpoint per hour | Off | On | Prod only. |
| Container Registry | SKU | Basic | Standard | |

## Watching it

- **Cost Management → Cost analysis**, scoped to the resource group, grouped by *service name*. Every resource has the tags `project=careflow-ai`, `environment=<env>` and `dataClassification=synthetic-only` for filtering.
- Review monthly with the KPI report: cost per verified turnover is the number that matters.
