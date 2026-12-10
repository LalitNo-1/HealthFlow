# Entra ID app registrations

App registrations live in Microsoft Graph, not Azure Resource Manager, so they are not in the
Bicep templates. Create them once per environment (a tenant admin, or someone with the
*Application Administrator* role). **Nothing here runs automatically.**

## 1. API: `careflow-healthflow-<env>`

| Setting | Value |
|---|---|
| Application ID URI | `api://careflow-healthflow-<env>` → Bicep `entraApiAudience` |
| Exposed scope | `Access` (admins and users can consent) → `entraApiScope` = `api://careflow-healthflow-<env>/Access` |
| App roles | [`app-roles.json`](app-roles.json): five user roles plus `HealthFlow.Events.Write` (application) |
| Access token version | v2 (`api.requestedAccessTokenVersion = 2`). The backend validates the v2 issuer. |
| Enterprise app → *Assignment required* | **Yes**. Users without a role assignment get no token for the API. |

Assign roles to **groups** (for example `HealthFlow-BedManagers`), not to individuals.

## 2. SPA: `careflow-control-center-<env>`

| Setting | Value |
|---|---|
| Platform | Single-page application, redirect URI = the `frontendUrl` Bicep output |
| API permissions | `careflow-healthflow-<env>` / `Access` (delegated), admin-consented |
| Client id | → Bicep `entraSpaClientId` |
| Implicit grant | Off (MSAL uses auth code + PKCE) |

## 3. Event publishers

Each hospital integration service authenticates with its own managed identity. Grant that
identity the `HealthFlow.Events.Write` app role on the API (an app role assignment on the API's
service principal). Its tokens are app-only (`idtyp=app`), so they cannot sign in to the
Control Center.

## Example (Azure CLI, review before running)

```bash
API_ID=$(az ad app create --display-name careflow-healthflow-dev \
  --identifier-uris api://careflow-healthflow-dev \
  --app-roles @infra/entra/app-roles.json --query appId -o tsv)
az ad app update --id "$API_ID" --set api.requestedAccessTokenVersion=2
az ad sp create --id "$API_ID"
# Then add the "Access" scope, create the SPA registration, and assign groups to roles.
```

Role mapping in code: `APP_ROLE_MAP` in [`backend/app/auth.py`](../../backend/app/auth.py).
