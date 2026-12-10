using 'main.bicep'

// Development environment: public endpoints for PaaS services (Entra-only auth everywhere),
// burstable Postgres, Standard Service Bus. Placeholders in <> must be filled before use.
param environmentName = 'dev'
param imageTag = '<git-sha>'
param entraApiAudience = 'api://careflow-healthflow-dev'
param entraSpaClientId = '<spa-client-id>'
param entraApiScope = 'api://careflow-healthflow-dev/Access'
param hospitalSystemsBaseUrl = 'https://<hospital-integration-dev-host>'
param hospitalApiScope = 'api://<hospital-integration-app-id>/.default'
// Short timeouts make the end-to-end demo scenarios finish quickly in dev.
param inspectionTimeoutSeconds = 300
param workOrderSlaSeconds = 1800

// Budget alerts (see docs/azure/cost-and-budgets.md). Use a team list, not a person.
param monthlyBudget = 300
param budgetContactEmails = [] // e.g. ['<team-list>@<org-domain>']
