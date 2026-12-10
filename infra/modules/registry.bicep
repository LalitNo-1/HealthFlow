// Container registry: admin user disabled; pulls via managed identity (AcrPull) only.
param location string
param namePrefix string
param sku string
param pullPrincipalIds array
param workspaceId string
param tags object

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: replace('cr${namePrefix}', '-', '')
  location: location
  tags: tags
  sku: { name: sku }
  properties: {
    adminUserEnabled: false // anonymous pull is off by default (not settable in this API version)
    publicNetworkAccess: 'Enabled' // CI pushes from GitHub-hosted runners; see docs/azure/security.md
  }
}

resource acrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for p in pullPrincipalIds: {
  name: guid(acr.id, p, 'acrpull')
  scope: acr
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '7f951dda-4ed3-4680-a7ca-43fe172d538d')
    principalId: p
    principalType: 'ServicePrincipal'
  }
}]

resource diag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: acr
  properties: {
    workspaceId: workspaceId
    logs: [ { categoryGroup: 'allLogs', enabled: true } ]
    metrics: [ { category: 'AllMetrics', enabled: true } ]
  }
}

output loginServer string = acr.properties.loginServer
output name string = acr.name
