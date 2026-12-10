// Key Vault (RBAC mode, purge protection). The system needs no passwords or keys (managed
// identities everywhere); the vault holds the Application Insights connection string, which
// Container Apps reads by reference, and is the home for any future connector certificates.
param location string
param namePrefix string
param tenantId string
param privateNetworking bool
param readerPrincipalIds array
param workspaceId string
param subnetId string
param vnetId string
param appInsightsName string
param tags object

resource appi 'Microsoft.Insights/components@2020-02-02' existing = {
  name: appInsightsName
}

resource kv 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: take('kv-${namePrefix}', 24)
  location: location
  tags: tags
  properties: {
    tenantId: tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    enablePurgeProtection: true
    softDeleteRetentionInDays: 90
    publicNetworkAccess: privateNetworking ? 'Disabled' : 'Enabled'
    networkAcls: { defaultAction: privateNetworking ? 'Deny' : 'Allow', bypass: 'AzureServices' }
  }
}

resource appiSecret 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: kv
  name: 'appinsights-connection-string'
  properties: { value: appi.properties.ConnectionString }
}

resource secretsUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for p in readerPrincipalIds: {
  name: guid(kv.id, p, 'kv-secrets-user')
  scope: kv
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '4633458b-17de-408a-b874-0445c86b69e6')
    principalId: p
    principalType: 'ServicePrincipal'
  }
}]

module pe 'private-endpoint.bicep' = if (privateNetworking) {
  name: 'pe-keyvault'
  params: {
    location: location
    name: kv.name
    targetResourceId: kv.id
    groupId: 'vault'
    privateDnsZoneName: 'privatelink.vaultcore.azure.net'
    subnetId: subnetId
    vnetId: vnetId
    tags: tags
  }
}

resource diag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: kv
  properties: {
    workspaceId: workspaceId
    logs: [ { categoryGroup: 'audit', enabled: true } ]
    metrics: [ { category: 'AllMetrics', enabled: true } ]
  }
}

output name string = kv.name
output appInsightsSecretUri string = appiSecret.properties.secretUri
