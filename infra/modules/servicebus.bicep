// Service Bus: the event transport. Sessions (per-bed ordering), duplicate detection
// (message_id = event_id), broker dead-letter queue. Entra-only (local SAS auth disabled).
param location string
param namePrefix string
param sku string
param privateNetworking bool
param queueName string
param maxDeliveryCount int = 10
param senderReceiverPrincipalId string
param workspaceId string
param subnetId string
param vnetId string
param tags object

resource ns 'Microsoft.ServiceBus/namespaces@2022-10-01-preview' = {
  name: 'sb-${namePrefix}'
  location: location
  tags: tags
  sku: sku == 'Premium' ? { name: sku, tier: sku, capacity: 1 } : { name: sku, tier: sku }
  properties: {
    disableLocalAuth: true
    minimumTlsVersion: '1.2'
    publicNetworkAccess: privateNetworking ? 'Disabled' : 'Enabled'
    zoneRedundant: sku == 'Premium'
  }
}

resource queue 'Microsoft.ServiceBus/namespaces/queues@2022-10-01-preview' = {
  parent: ns
  name: queueName
  properties: {
    requiresSession: true
    requiresDuplicateDetection: true
    duplicateDetectionHistoryTimeWindow: 'PT30M'
    maxDeliveryCount: maxDeliveryCount
    lockDuration: 'PT1M'
    defaultMessageTimeToLive: 'P14D'
    deadLetteringOnMessageExpiration: true
    enableBatchedOperations: true
  }
}

// Least privilege, scoped to the one queue: the relay sends, the worker receives.
var roles = {
  sender: '69a216fc-b8fb-44d8-bc22-1f3c2cd27a39' // Azure Service Bus Data Sender
  receiver: '4f6d3b9b-027b-4f4c-9142-0e5a2a2247e0' // Azure Service Bus Data Receiver
}

resource roleAssignments 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for r in items(roles): {
  name: guid(queue.id, senderReceiverPrincipalId, r.value)
  scope: queue
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', r.value)
    principalId: senderReceiverPrincipalId
    principalType: 'ServicePrincipal'
  }
}]

module pe 'private-endpoint.bicep' = if (privateNetworking) {
  name: 'pe-servicebus'
  params: {
    location: location
    name: 'sb-${namePrefix}'
    targetResourceId: ns.id
    groupId: 'namespace'
    privateDnsZoneName: 'privatelink.servicebus.windows.net'
    subnetId: subnetId
    vnetId: vnetId
    tags: tags
  }
}

resource diag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: ns
  properties: {
    workspaceId: workspaceId
    logs: [ { categoryGroup: 'allLogs', enabled: true } ]
    metrics: [ { category: 'AllMetrics', enabled: true } ]
  }
}

output namespaceName string = ns.name
output fullyQualifiedNamespace string = '${ns.name}.servicebus.windows.net'
output queueName string = queue.name
