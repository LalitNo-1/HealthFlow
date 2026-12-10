# Deployment guide (Azure)

> **Status: templates only. Nothing has been deployed from this repository.** Every step below is
> manual or needs a human to start it and approve it.

## Prerequisites (once per environment)

1. **Resource group** in the target subscription, e.g. `rg-careflow-dev`.
2. **Entra app registrations** for the API and the SPA, and role-group assignments: see [`infra/entra/README.md`](../../infra/entra/README.md).
3. **Deploy identity for GitHub** (OIDC, no secret):
   - An Entra app registration with a federated credential for `repo:<org>/<repo>:environment:<env>`.
   - Roles on the resource group: *Contributor* and *Role Based Access Control Administrator* (constrained to the roles used in the templates). The second one lets the templates create the managed-identity role assignments.
4. **GitHub Environment** `dev` / `prod` with **required reviewers**, and these variables: `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `AZURE_RESOURCE_GROUP`.
5. Fill the `<placeholders>` in `infra/main.<env>.bicepparam`.
6. Azure OpenAI quota for the chosen model in the region.

## Deploy

Start **Actions → deploy → Run workflow** and pick the environment. After reviewer approval it runs:

| Step | What happens |
|---|---|
| what-if | Shows the planned resource changes in the log |
| Stage 1 | Platform: network, Postgres, Service Bus, OpenAI, Key Vault, registry, identities |
| Images | Builds and pushes `careflow-backend:<sha>` and `careflow-frontend:<sha>` |
| Stage 2 | Creates or updates `job-<p>-migrate` with the new image, runs it and waits. The job applies Alembic migrations, creates the checkpoint tables, creates the runtime DB role and applies its grants. |
| Stage 3 | Backend, worker and frontend move to the new image |
| Smoke | UI returns 200, `/api/health` is ok, public `POST /api/events` returns 403 |

Manual equivalent (for a first look in a sandbox subscription):

```bash
az deployment group what-if -g rg-careflow-dev -f infra/main.bicep -p infra/main.dev.bicepparam -p imageTag=<sha>
```

## After the first deploy

- Add the `frontendUrl` output as the SPA redirect URI.
- Grant each hospital integration's identity the `HealthFlow.Events.Write` app role.
- A new environment starts with the **kill switch ON** (`CAREFLOW_KILL_SWITCH_DEFAULT=true`). Turn it off only after a dry run: see [runbooks/kill-switch.md](runbooks/kill-switch.md).

## Startup guard

Backend, worker and migrate job call `hardening.enforce()`. Outside `CAREFLOW_ENVIRONMENT=local`, the process **refuses to start** if any of these are set:

- dev auth
- demo mode
- a dev token secret
- SQLite, or a stored DB password
- the DB-inbox queue
- SQLite checkpoints
- plain-http hospital URLs (staging and prod)
- an `AZURE_OPENAI_API_KEY`

The error lists every problem. The fix is a parameter change, never a code change.

## Rollback

Re-run the workflow from the previous good commit. Migrations are forward-only in deployed environments. Write them expand/contract, so the previous image works against the new schema. For a data problem, restore Postgres to a point in time (Flexible Server PITR, 7 to 35 days) into a new server and repoint the apps.

## Cost notes (dev defaults)

Burstable B1ms Postgres, Standard Service Bus, consumption Container Apps (worker minimum 1 replica), 30-day logs. Prod adds HA Postgres, Premium Service Bus and private endpoints.
