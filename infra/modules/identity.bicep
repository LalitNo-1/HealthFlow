// User-assigned managed identities. Separate identities = separate blast radius:
//   app     - backend + worker runtime: data-plane access only (Service Bus, OpenAI, DB DML)
//   migrate - the schema job: PostgreSQL Entra administrator; nothing else
//   web     - the frontend: image pull only
param location string
param namePrefix string
param tags object

resource app 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-${namePrefix}-app'
  location: location
  tags: tags
}

resource migrate 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-${namePrefix}-migrate'
  location: location
  tags: tags
}

resource web 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-${namePrefix}-web'
  location: location
  tags: tags
}

output appId string = app.id
output appName string = app.name
output appPrincipalId string = app.properties.principalId
output appClientId string = app.properties.clientId
output migrateId string = migrate.id
output migrateName string = migrate.name
output migratePrincipalId string = migrate.properties.principalId
output migrateClientId string = migrate.properties.clientId
output webId string = web.id
output webPrincipalId string = web.properties.principalId
output webClientId string = web.properties.clientId
