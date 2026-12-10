// Container Apps environment (VNet-integrated) with:
//   ca-backend   internal-only API (reachable from the frontend proxy and the VNet)
//   ca-worker    no ingress; the event-driven agent loop; scales on Service Bus backlog
//   ca-frontend  the only public endpoint (HTTPS); static UI + /api proxy to the backend
//   job-migrate  manual job: Alembic + checkpoint tables + least-privilege DB role for the app
// Staged rollout (see .github/workflows/deploy.yml): infra -> push images -> job -> run job -> apps,
// so new code never starts against an old schema.
param location string
param namePrefix string
param environmentName string
param tags object
param workspaceName string
param acaSubnetId string
param registryServer string
param imageTag string

param appIdentityId string
param appIdentityClientId string
param appIdentityName string
param migrateIdentityId string
param migrateIdentityClientId string
param migrateIdentityName string
param webIdentityId string

param appInsightsSecretUri string
param postgresFqdn string
param databaseName string
param serviceBusNamespace string
param serviceBusQueue string
param openAiEndpoint string
param openAiDeployment string

param entraTenantId string
param entraApiAudience string
param entraSpaClientId string
param entraApiScope string
param hospitalSystemsBaseUrl string
param hospitalApiScope string
param policyVersion string
param inspectionTimeoutSeconds int
param workOrderSlaSeconds int
param backendMinReplicas int
param backendMaxReplicas int
param workerMinReplicas int
param workerMaxReplicas int
@description('Stage 2+: create the migrate job (images must already be in the registry).')
param deployJob bool
@description('Stage 3: create/update the apps (after the migrate job has run).')
param deployApps bool

resource law 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = {
  name: workspaceName
}

resource env 'Microsoft.App/managedEnvironments@2025-01-01' = {
  name: 'cae-${namePrefix}'
  location: location
  tags: tags
  properties: {
    vnetConfiguration: { infrastructureSubnetId: acaSubnetId, internal: false }
    workloadProfiles: [ { name: 'Consumption', workloadProfileType: 'Consumption' } ]
    zoneRedundant: environmentName == 'prod'
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: law.properties.customerId
        sharedKey: law.listKeys().primarySharedKey
      }
    }
  }
}

var backendImage = '${registryServer}/careflow-backend:${imageTag}'
var frontendImage = '${registryServer}/careflow-frontend:${imageTag}'

// Settings shared by backend, worker and migrate job. Every one of these is validated at
// startup by app/hardening.py: a deployed environment refuses local-only configuration.
var commonEnv = [
  { name: 'CAREFLOW_ENVIRONMENT', value: environmentName }
  { name: 'CAREFLOW_POLICY_VERSION', value: policyVersion }
  { name: 'CAREFLOW_LOG_LEVEL', value: 'INFO' }
  { name: 'CAREFLOW_DATABASE_ENTRA_AUTH', value: 'true' }
  { name: 'CAREFLOW_CHECKPOINT_BACKEND', value: 'postgres' }
  { name: 'CAREFLOW_QUEUE_BACKEND', value: 'servicebus' }
  { name: 'CAREFLOW_SERVICEBUS_FULLY_QUALIFIED_NAMESPACE', value: serviceBusNamespace }
  { name: 'CAREFLOW_SERVICEBUS_QUEUE_NAME', value: serviceBusQueue }
  { name: 'CAREFLOW_AUTH_MODE', value: 'entra' }
  { name: 'CAREFLOW_ENTRA_TENANT_ID', value: entraTenantId }
  { name: 'CAREFLOW_ENTRA_API_AUDIENCE', value: entraApiAudience }
  { name: 'CAREFLOW_ENTRA_SPA_CLIENT_ID', value: entraSpaClientId }
  { name: 'CAREFLOW_ENTRA_API_SCOPE', value: entraApiScope }
  { name: 'CAREFLOW_DEMO_MODE', value: 'false' }
  // First start of a new environment: no external writes until an operator turns this off.
  { name: 'CAREFLOW_KILL_SWITCH_DEFAULT', value: 'true' }
  { name: 'CAREFLOW_LLM_PROVIDER', value: 'azure' }
  { name: 'AZURE_OPENAI_ENDPOINT', value: openAiEndpoint }
  { name: 'AZURE_OPENAI_DEPLOYMENT', value: openAiDeployment }
  { name: 'CAREFLOW_MOCK_BASE_URL', value: hospitalSystemsBaseUrl }
  { name: 'CAREFLOW_HOSPITAL_API_SCOPE', value: hospitalApiScope }
  { name: 'CAREFLOW_INSPECTION_TIMEOUT_SECONDS', value: string(inspectionTimeoutSeconds) }
  { name: 'CAREFLOW_WORK_ORDER_SLA_SECONDS', value: string(workOrderSlaSeconds) }
  { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', secretRef: 'appinsights-connection-string' }
]
// Runtime identity: the DB user is the managed identity's name; the password is a token.
var runtimeEnv = concat(commonEnv, [
  { name: 'AZURE_CLIENT_ID', value: appIdentityClientId }
  { name: 'CAREFLOW_DATABASE_URL', value: 'postgresql+psycopg://${appIdentityName}@${postgresFqdn}:5432/${databaseName}?sslmode=require' }
  { name: 'CAREFLOW_CHECKPOINT_SETUP_ON_START', value: 'false' }
])

var appSecrets = [
  { name: 'appinsights-connection-string', keyVaultUrl: appInsightsSecretUri, identity: appIdentityId }
]

resource backend 'Microsoft.App/containerApps@2025-01-01' = if (deployApps) {
  name: 'ca-${namePrefix}-backend'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${appIdentityId}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: false // not on the internet; the frontend proxies /api, integrations use the VNet
        targetPort: 8000
        transport: 'http'
        allowInsecure: false
      }
      registries: [ { server: registryServer, identity: appIdentityId } ]
      secrets: appSecrets
    }
    template: {
      containers: [
        {
          name: 'backend'
          image: backendImage
          env: runtimeEnv
          resources: { cpu: json('0.5'), memory: '1Gi' }
          probes: [
            { type: 'Liveness', httpGet: { path: '/health', port: 8000 }, periodSeconds: 15 }
            { type: 'Readiness', httpGet: { path: '/health/ready', port: 8000 }, periodSeconds: 10 }
          ]
        }
      ]
      scale: {
        minReplicas: backendMinReplicas
        maxReplicas: backendMaxReplicas
        rules: [ { name: 'http', http: { metadata: { concurrentRequests: '50' } } } ]
      }
    }
  }
}

resource worker 'Microsoft.App/containerApps@2025-01-01' = if (deployApps) {
  name: 'ca-${namePrefix}-worker'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${appIdentityId}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      registries: [ { server: registryServer, identity: appIdentityId } ]
      secrets: appSecrets
    }
    template: {
      containers: [
        {
          name: 'worker'
          image: backendImage
          command: [ 'python', '-m', 'app.worker' ]
          env: runtimeEnv
          resources: { cpu: json('0.5'), memory: '1Gi' }
        }
      ]
      scale: {
        // Never zero: the worker also runs the timeout sweeper (inspection / SLA escalations).
        minReplicas: workerMinReplicas
        maxReplicas: workerMaxReplicas
        rules: [
          {
            name: 'servicebus-backlog'
            custom: {
              type: 'azure-servicebus'
              metadata: { namespace: split(serviceBusNamespace, '.')[0], queueName: serviceBusQueue, messageCount: '20' }
              identity: appIdentityId // KEDA authenticates with the managed identity (no SAS)
            }
          }
        ]
      }
    }
  }
}

resource frontend 'Microsoft.App/containerApps@2025-01-01' = if (deployApps) {
  name: 'ca-${namePrefix}-frontend'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${webIdentityId}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: { external: true, targetPort: 8080, transport: 'http', allowInsecure: false }
      registries: [ { server: registryServer, identity: webIdentityId } ]
    }
    template: {
      containers: [
        {
          name: 'frontend'
          image: frontendImage
          env: [
            { name: 'BACKEND_UPSTREAM', value: 'https://${backend!.properties.configuration.ingress.fqdn}' }
          ]
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
          probes: [ { type: 'Liveness', httpGet: { path: '/', port: 8080 }, periodSeconds: 30 } ]
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 3 }
    }
  }
}

resource migrateJob 'Microsoft.App/jobs@2025-01-01' = if (deployJob) {
  name: 'job-${namePrefix}-migrate'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${migrateIdentityId}': {}, '${appIdentityId}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 900
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      registries: [ { server: registryServer, identity: appIdentityId } ]
      secrets: appSecrets
    }
    template: {
      containers: [
        {
          name: 'migrate'
          image: backendImage
          command: [ 'python', '-m', 'app.setup_db' ]
          env: concat(commonEnv, [
            { name: 'AZURE_CLIENT_ID', value: migrateIdentityClientId }
            { name: 'CAREFLOW_DATABASE_URL', value: 'postgresql+psycopg://${migrateIdentityName}@${postgresFqdn}:5432/${databaseName}?sslmode=require' }
            { name: 'CAREFLOW_APP_DB_PRINCIPAL', value: appIdentityName }
          ])
          resources: { cpu: json('0.5'), memory: '1Gi' }
        }
      ]
    }
  }
}

output frontendUrl string = deployApps ? 'https://${frontend!.properties.configuration.ingress.fqdn}' : ''
output backendInternalFqdn string = deployApps ? backend!.properties.configuration.ingress.fqdn : ''
output migrateJobName string = 'job-${namePrefix}-migrate'
output environmentName string = env.name
