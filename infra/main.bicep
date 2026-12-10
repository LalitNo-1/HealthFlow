// CareFlow AI / HealthFlow: Azure landing for one environment (resource-group scope).
// TEMPLATES ONLY. Nothing in this repository deploys automatically; see docs/azure/deployment.md.
targetScope = 'resourceGroup'

@allowed([ 'dev', 'test', 'staging', 'prod' ])
param environmentName string
param location string = resourceGroup().location
@description('Prefix for every resource name. The suffix keeps globally-unique names (registry, vault, Service Bus, OpenAI, PostgreSQL) from colliding.')
@maxLength(20)
param namePrefix string = 'cf-${environmentName}-${take(uniqueString(resourceGroup().id), 6)}'
@description('Image tag to run (CI pushes careflow-backend and careflow-frontend with the git SHA).')
param imageTag string

// --- Entra ID (app registrations are created separately; see infra/entra/README.md) -------
param entraTenantId string = tenant().tenantId
@description('API app registration Application ID URI, e.g. api://careflow-healthflow-prod')
param entraApiAudience string
@description('Control Center SPA app registration client id')
param entraSpaClientId string
@description('Delegated scope the SPA requests, e.g. api://careflow-healthflow-prod/Access')
param entraApiScope string

// --- Integration with the hospital systems ------------------------------------------------
@description('Base URL of the hospital integration APIs (https in staging/prod).')
param hospitalSystemsBaseUrl string
@description('Entra scope for connector calls, e.g. api://hospital-integration/.default')
param hospitalApiScope string

// --- Sizing / resilience --------------------------------------------------------------------
param privateNetworking bool = environmentName == 'prod'
param postgresSkuName string = environmentName == 'prod' ? 'Standard_D2ds_v5' : 'Standard_B1ms'
param postgresSkuTier string = environmentName == 'prod' ? 'GeneralPurpose' : 'Burstable'
param postgresStorageGB int = 32
param postgresHighAvailability bool = environmentName == 'prod'
param postgresBackupRetentionDays int = environmentName == 'prod' ? 35 : 7
param serviceBusSku string = privateNetworking ? 'Premium' : 'Standard'
param logRetentionDays int = environmentName == 'prod' ? 90 : 30
param openAiModel string = 'gpt-4o-mini'
param openAiModelVersion string = '2024-07-18'
param openAiCapacity int = 10
param backendMinReplicas int = environmentName == 'prod' ? 2 : 1
param workerMinReplicas int = 1
param workerMaxReplicas int = environmentName == 'prod' ? 5 : 2
param enableDeleteLocks bool = environmentName == 'prod'

// --- Staged rollout -------------------------------------------------------------------------
@description('Stage 1 (false): platform only. Stage 2+: also the migrate job (images pushed).')
param deployJob bool = true
@description('Stage 3: the apps themselves, after the migrate job has succeeded.')
param deployApps bool = true

// --- Cost --------------------------------------------------------------------------------------
@description('Monthly budget for this resource group (billing currency). 0 = no budget.')
param monthlyBudget int = environmentName == 'prod' ? 1500 : 300
@description('Budget alert recipients (a team distribution list). Empty = no budget is created.')
param budgetContactEmails array = []
param budgetActionGroupId string = ''
param budgetStartDate string = utcNow('yyyy-MM-01')

// --- Policy -----------------------------------------------------------------------------------
param policyVersion string = '2026.12-p1'
param inspectionTimeoutSeconds int = 1800
param workOrderSlaSeconds int = 3600

var tags = {
  project: 'careflow-ai'
  module: 'healthflow'
  environment: environmentName
  dataClassification: 'synthetic-only'
}
var queueName = 'healthflow-events'

module monitoring 'modules/monitoring.bicep' = {
  name: 'monitoring'
  params: { location: location, namePrefix: namePrefix, retentionDays: logRetentionDays, tags: tags }
}

module identity 'modules/identity.bicep' = {
  name: 'identity'
  params: { location: location, namePrefix: namePrefix, tags: tags }
}

module network 'modules/network.bicep' = {
  name: 'network'
  params: { location: location, namePrefix: namePrefix, tags: tags }
}

module registry 'modules/registry.bicep' = {
  name: 'registry'
  params: {
    location: location
    namePrefix: namePrefix
    sku: environmentName == 'prod' ? 'Standard' : 'Basic'
    pullPrincipalIds: [ identity.outputs.appPrincipalId, identity.outputs.webPrincipalId ]
    workspaceId: monitoring.outputs.workspaceId
    tags: tags
  }
}

module keyvault 'modules/keyvault.bicep' = {
  name: 'keyvault'
  params: {
    location: location
    namePrefix: namePrefix
    tenantId: entraTenantId
    privateNetworking: privateNetworking
    readerPrincipalIds: [ identity.outputs.appPrincipalId ]
    workspaceId: monitoring.outputs.workspaceId
    subnetId: network.outputs.privateEndpointSubnetId
    vnetId: network.outputs.vnetId
    appInsightsName: monitoring.outputs.appInsightsName
    tags: tags
  }
}

module postgres 'modules/postgres.bicep' = {
  name: 'postgres'
  params: {
    location: location
    namePrefix: namePrefix
    tenantId: entraTenantId
    subnetId: network.outputs.postgresSubnetId
    vnetId: network.outputs.vnetId
    adminIdentityName: identity.outputs.migrateName
    adminIdentityPrincipalId: identity.outputs.migratePrincipalId
    skuName: postgresSkuName
    skuTier: postgresSkuTier
    storageSizeGB: postgresStorageGB
    highAvailability: postgresHighAvailability
    geoRedundantBackup: environmentName == 'prod'
    backupRetentionDays: postgresBackupRetentionDays
    workspaceId: monitoring.outputs.workspaceId
    tags: tags
  }
}

module servicebus 'modules/servicebus.bicep' = {
  name: 'servicebus'
  params: {
    location: location
    namePrefix: namePrefix
    sku: serviceBusSku
    privateNetworking: privateNetworking
    queueName: queueName
    senderReceiverPrincipalId: identity.outputs.appPrincipalId
    workspaceId: monitoring.outputs.workspaceId
    subnetId: network.outputs.privateEndpointSubnetId
    vnetId: network.outputs.vnetId
    tags: tags
  }
}

module openai 'modules/openai.bicep' = {
  name: 'openai'
  params: {
    location: location
    namePrefix: namePrefix
    privateNetworking: privateNetworking
    modelName: openAiModel
    modelVersion: openAiModelVersion
    deploymentName: openAiModel
    capacity: openAiCapacity
    userPrincipalId: identity.outputs.appPrincipalId
    workspaceId: monitoring.outputs.workspaceId
    subnetId: network.outputs.privateEndpointSubnetId
    vnetId: network.outputs.vnetId
    tags: tags
  }
}

module apps 'modules/containerapps.bicep' = {
  name: 'containerapps'
  params: {
    location: location
    namePrefix: namePrefix
    environmentName: environmentName
    tags: tags
    workspaceName: monitoring.outputs.workspaceName
    acaSubnetId: network.outputs.acaSubnetId
    registryServer: registry.outputs.loginServer
    imageTag: imageTag
    appIdentityId: identity.outputs.appId
    appIdentityClientId: identity.outputs.appClientId
    appIdentityName: identity.outputs.appName
    migrateIdentityId: identity.outputs.migrateId
    migrateIdentityClientId: identity.outputs.migrateClientId
    migrateIdentityName: identity.outputs.migrateName
    webIdentityId: identity.outputs.webId
    appInsightsSecretUri: keyvault.outputs.appInsightsSecretUri
    postgresFqdn: postgres.outputs.fqdn
    databaseName: postgres.outputs.databaseName
    serviceBusNamespace: servicebus.outputs.fullyQualifiedNamespace
    serviceBusQueue: servicebus.outputs.queueName
    openAiEndpoint: openai.outputs.endpoint
    openAiDeployment: openai.outputs.deploymentName
    entraTenantId: entraTenantId
    entraApiAudience: entraApiAudience
    entraSpaClientId: entraSpaClientId
    entraApiScope: entraApiScope
    hospitalSystemsBaseUrl: hospitalSystemsBaseUrl
    hospitalApiScope: hospitalApiScope
    policyVersion: policyVersion
    inspectionTimeoutSeconds: inspectionTimeoutSeconds
    workOrderSlaSeconds: workOrderSlaSeconds
    backendMinReplicas: backendMinReplicas
    backendMaxReplicas: 5
    workerMinReplicas: workerMinReplicas
    workerMaxReplicas: workerMaxReplicas
    deployJob: deployJob
    deployApps: deployApps
  }
}

module budget 'modules/budget.bicep' = if (monthlyBudget > 0 && !empty(budgetContactEmails)) {
  name: 'budget'
  params: {
    budgetName: 'budget-${namePrefix}'
    amount: monthlyBudget
    contactEmails: budgetContactEmails
    actionGroupId: budgetActionGroupId
    startDate: budgetStartDate
  }
}

// Production: a resource-group delete lock so the data stores (append-only audit log, case
// history, queue) can't be removed by accident. Remove deliberately, with change control.
resource rgLock 'Microsoft.Authorization/locks@2020-05-01' = if (enableDeleteLocks) {
  name: 'lock-careflow-data'
  properties: { level: 'CanNotDelete', notes: 'Holds the append-only audit log and case history.' }
  dependsOn: [ postgres, servicebus ]
}

output frontendUrl string = apps.outputs.frontendUrl
output backendInternalFqdn string = apps.outputs.backendInternalFqdn
output migrateJobName string = apps.outputs.migrateJobName
output registryLoginServer string = registry.outputs.loginServer
output appIdentityClientId string = identity.outputs.appClientId
output postgresFqdn string = postgres.outputs.fqdn
