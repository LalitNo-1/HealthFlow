using 'main.bicep'

// Production: private endpoints, Premium Service Bus, zone-redundant HA Postgres with
// geo-redundant backups, delete locks. Placeholders in <> must be filled before use.
param environmentName = 'prod'
param imageTag = '<git-sha>'
param entraApiAudience = 'api://careflow-healthflow-prod'
param entraSpaClientId = '<spa-client-id>'
param entraApiScope = 'api://careflow-healthflow-prod/Access'
param hospitalSystemsBaseUrl = 'https://<hospital-integration-host>'
param hospitalApiScope = 'api://<hospital-integration-app-id>/.default'
param privateNetworking = true
param openAiCapacity = 30

// Budget alerts (see docs/azure/cost-and-budgets.md). Use a team list, not a person.
param monthlyBudget = 1500
param budgetContactEmails = [] // e.g. ['<team-list>@<org-domain>']
