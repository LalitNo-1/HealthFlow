// Azure OpenAI: keyless (local auth disabled), managed-identity access only, one deployment.
// The model only extracts/plans; every action is still authorized by the policy gateway.
param location string
param namePrefix string
param privateNetworking bool
param modelName string
param modelVersion string
param deploymentName string
param capacity int
param userPrincipalId string
param workspaceId string
param subnetId string
param vnetId string
param tags object

resource account 'Microsoft.CognitiveServices/accounts@2024-10-01' = {
  name: 'oai-${namePrefix}'
  location: location
  tags: tags
  kind: 'OpenAI'
  sku: { name: 'S0' }
  properties: {
    customSubDomainName: 'oai-${namePrefix}'
    disableLocalAuth: true
    publicNetworkAccess: privateNetworking ? 'Disabled' : 'Enabled'
    networkAcls: { defaultAction: privateNetworking ? 'Deny' : 'Allow' }
  }
}

resource deployment 'Microsoft.CognitiveServices/accounts/deployments@2024-10-01' = {
  parent: account
  name: deploymentName
  sku: { name: 'GlobalStandard', capacity: capacity }
  properties: {
    model: { format: 'OpenAI', name: modelName, version: modelVersion }
    versionUpgradeOption: 'NoAutoUpgrade' // model changes are deliberate (re-run the eval suite)
  }
}

resource openAiUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(account.id, userPrincipalId, 'openai-user')
  scope: account
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd')
    principalId: userPrincipalId
    principalType: 'ServicePrincipal'
  }
}

module pe 'private-endpoint.bicep' = if (privateNetworking) {
  name: 'pe-openai'
  params: {
    location: location
    name: 'oai-${namePrefix}'
    targetResourceId: account.id
    groupId: 'account'
    privateDnsZoneName: 'privatelink.openai.azure.com'
    subnetId: subnetId
    vnetId: vnetId
    tags: tags
  }
}

resource diag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: account
  properties: {
    workspaceId: workspaceId
    logs: [ { categoryGroup: 'audit', enabled: true } ]
    metrics: [ { category: 'AllMetrics', enabled: true } ]
  }
}

output endpoint string = account.properties.endpoint
output deploymentName string = deployment.name
