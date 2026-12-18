targetScope = 'resourceGroup'

param location string = resourceGroup().location
@minLength(3)
@maxLength(20)
param namePrefix string
param vnetCidr string = '10.80.0.0/16'
param appsSubnetCidr string = '10.80.0.0/23'
param databaseSubnetCidr string = '10.80.2.0/24'
param postgresServerName string
param postgresAdmin string
@secure()
param postgresAdminPassword string
param tenantId string = tenant().tenantId
param entraClientId string
param keyVaultName string
param keyVaultResourceGroup string = resourceGroup().name
param registryName string
param registryResourceGroup string = resourceGroup().name
param imageDigest string
param deployApplication bool = false
@description('Keep false until Easy Auth and migrations are verified.')
param enablePilotIngress bool = false
param databaseRuntimeSecretName string = 'dejaops-database-runtime'
param databaseMigrationSecretName string = 'dejaops-database-migration'
param entraSecretName string = 'dejaops-entra-client-secret'
param azureMonitorEnabled bool = false
param azureMonitorMappings string = '{}'
@allowed(['disabled', 'groq', 'ollama', 'openai_compatible'])
param llmProvider string = 'disabled'
param llmBaseUrl string = ''
param llmModel string = ''
param llmKeySecretName string = ''
@description('Existing approved Azure Monitor action group for database alerts.')
param alertActionGroupId string = ''

resource vault 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: keyVaultName
  scope: resourceGroup(keyVaultResourceGroup)
}

resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = {
  name: registryName
  scope: resourceGroup(registryResourceGroup)
}

resource network 'Microsoft.Network/virtualNetworks@2023-09-01' = {
  name: '${namePrefix}-vnet'
  location: location
  properties: {
    addressSpace: { addressPrefixes: [vnetCidr] }
    subnets: [
      {
        name: 'apps'
        properties: {
          addressPrefix: appsSubnetCidr
          delegations: [{ name: 'container-apps', properties: { serviceName: 'Microsoft.App/environments' } }]
        }
      }
      {
        name: 'postgres'
        properties: {
          addressPrefix: databaseSubnetCidr
          delegations: [{ name: 'postgres', properties: { serviceName: 'Microsoft.DBforPostgreSQL/flexibleServers' } }]
        }
      }
    ]
  }
}

resource postgresDns 'Microsoft.Network/privateDnsZones@2020-06-01' = {
  name: '${namePrefix}.postgres.database.azure.com'
  location: 'global'
}

resource postgresDnsLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = {
  parent: postgresDns
  name: 'pilot'
  location: 'global'
  properties: {
    virtualNetwork: { id: network.id }
    registrationEnabled: false
  }
}

resource postgres 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' = {
  name: postgresServerName
  location: location
  sku: { name: 'Standard_D2ds_v5', tier: 'GeneralPurpose' }
  properties: {
    administratorLogin: postgresAdmin
    administratorLoginPassword: postgresAdminPassword
    version: '16'
    storage: { storageSizeGB: 64 }
    backup: { backupRetentionDays: 14, geoRedundantBackup: 'Disabled' }
    network: {
      delegatedSubnetResourceId: resourceId('Microsoft.Network/virtualNetworks/subnets', network.name, 'postgres')
      privateDnsZoneArmResourceId: postgresDns.id
      publicNetworkAccess: 'Disabled'
    }
  }
  dependsOn: [postgresDnsLink]
}

resource database 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2024-08-01' = {
  parent: postgres
  name: 'dejaops'
  properties: { charset: 'UTF8', collation: 'en_US.utf8' }
}

var databaseAlerts = [
  { metric: 'cpu_percent', threshold: 80 }
  { metric: 'storage_percent', threshold: 85 }
]

resource dbAlerts 'Microsoft.Insights/metricAlerts@2018-03-01' = [for signal in databaseAlerts: if (!empty(alertActionGroupId)) {
  name: '${namePrefix}-db-${signal.metric}'
  location: 'global'
  properties: {
    description: 'Pilot database ${signal.metric} exceeds threshold'
    enabled: true
    severity: 2
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M'
    scopes: [postgres.id]
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [{
        name: 'DatabaseThreshold'
        criterionType: 'StaticThresholdCriterion'
        metricNamespace: 'Microsoft.DBforPostgreSQL/flexibleServers'
        metricName: signal.metric
        timeAggregation: 'Average'
        operator: 'GreaterThan'
        threshold: signal.threshold
      }]
    }
    actions: [{ actionGroupId: alertActionGroupId }]
  }
}]

resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${namePrefix}-logs'
  location: location
  properties: { sku: { name: 'PerGB2018' }, retentionInDays: 30 }
}

resource environment 'Microsoft.App/managedEnvironments@2025-01-01' = {
  name: '${namePrefix}-aca'
  location: location
  properties: {
    vnetConfiguration: {
      infrastructureSubnetId: resourceId('Microsoft.Network/virtualNetworks/subnets', network.name, 'apps')
      internal: true
    }
    workloadProfiles: [{ name: 'Consumption', workloadProfileType: 'Consumption' }]
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: workspace.properties.customerId
        sharedKey: workspace.listKeys().primarySharedKey
      }
    }
  }
}

module appDns 'private-dns.bicep' = {
  name: 'pilot-environment-dns'
  params: {
    domain: environment.properties.defaultDomain
    staticIp: environment.properties.staticIp
    vnetId: network.id
  }
}

resource runtime 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${namePrefix}-runtime'
  location: location
}

resource migrator 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${namePrefix}-migration'
  location: location
}

var runtimeAppName = '${namePrefix}-app'
var pilotOrigin = 'https://${runtimeAppName}.${environment.properties.defaultDomain}'
var image = '${registry.properties.loginServer}/dejaops@${imageDigest}'
var vaultUri = vault.properties.vaultUri
var runtimeSecrets = concat([
  { name: 'database', keyVaultUrl: '${vaultUri}secrets/${databaseRuntimeSecretName}', identity: runtime.id }
  { name: 'entra-secret', keyVaultUrl: '${vaultUri}secrets/${entraSecretName}', identity: runtime.id }
], empty(llmKeySecretName) ? [] : [
  { name: 'llm-key', keyVaultUrl: '${vaultUri}secrets/${llmKeySecretName}', identity: runtime.id }
])

// Deploy this resource only once operators have granted secret-specific Key Vault
// access and ACR pull permissions to the two managed identities.
resource app 'Microsoft.App/containerApps@2025-01-01' = if (deployApplication) {
  name: runtimeAppName
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${runtime.id}': {} }
  }
  properties: {
    managedEnvironmentId: environment.id
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: enablePilotIngress
        targetPort: 8000
        transport: 'http'
        allowInsecure: false
      }
      registries: [{ server: registry.properties.loginServer, identity: runtime.id }]
      secrets: runtimeSecrets
    }
    template: {
      containers: [
        {
          name: 'dejaops'
          image: image
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: concat([
            { name: 'DATABASE_URL', secretRef: 'database' }
            { name: 'DEMO_MODE', value: 'false' }
            { name: 'AZURE_PILOT', value: 'true' }
            { name: 'HINDSIGHT_ENABLED', value: 'false' }
            { name: 'SCHEMA_AUTO_CREATE', value: 'false' }
            { name: 'AUTH_PROVIDER', value: 'entra' }
            { name: 'AUTH_COOKIE_SECURE', value: 'true' }
            { name: 'ENTRA_TENANT_ID', value: tenantId }
            { name: 'ENTRA_CLIENT_ID', value: entraClientId }
            { name: 'CORS_ORIGINS', value: pilotOrigin }
            { name: 'AZURE_CLIENT_ID', value: runtime.properties.clientId }
            { name: 'AZURE_MONITOR_ENABLED', value: string(azureMonitorEnabled) }
            { name: 'AZURE_MONITOR_MAPPINGS', value: azureMonitorMappings }
            { name: 'LLM_PROVIDER', value: llmProvider }
            { name: 'LLM_BASE_URL', value: llmBaseUrl }
            { name: 'LLM_MODEL', value: llmModel }
          ], empty(llmKeySecretName) ? [] : [{ name: 'LLM_API_KEY', secretRef: 'llm-key' }])
          probes: [
            { type: 'Liveness', tcpSocket: { port: 8000 }, initialDelaySeconds: 10, periodSeconds: 15 }
            { type: 'Readiness', httpGet: { path: '/api/ready', port: 8000 }, periodSeconds: 10 }
          ]
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

resource auth 'Microsoft.App/containerApps/authConfigs@2025-01-01' = if (deployApplication) {
  parent: app
  name: 'current'
  properties: {
    platform: { enabled: true }
    globalValidation: { unauthenticatedClientAction: 'RedirectToLoginPage', redirectToProvider: 'azureactivedirectory' }
    identityProviders: {
      azureActiveDirectory: {
        enabled: true
        registration: {
          clientId: entraClientId
          clientSecretSettingName: 'entra-secret'
          openIdIssuer: '${az.environment().authentication.loginEndpoint}${tenantId}/v2.0'
        }
        validation: { allowedAudiences: [entraClientId] }
      }
    }
    httpSettings: { requireHttps: true }
  }
}

resource migration 'Microsoft.App/jobs@2025-01-01' = if (deployApplication) {
  name: '${namePrefix}-migration'
  location: location
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${migrator.id}': {} } }
  properties: {
    environmentId: environment.id
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 600
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      registries: [{ server: registry.properties.loginServer, identity: migrator.id }]
      secrets: [{ name: 'database', keyVaultUrl: '${vaultUri}secrets/${databaseMigrationSecretName}', identity: migrator.id }]
    }
    template: {
      containers: [{
        name: 'migrate'
        image: image
        command: ['python', '-m', 'alembic', '-c', 'backend/alembic.ini', 'upgrade', 'head']
        resources: { cpu: json('0.5'), memory: '1Gi' }
        env: [{ name: 'DATABASE_URL', secretRef: 'database' }]
      }]
    }
  }
}

output dashboardOrigin string = pilotOrigin
output postgresHost string = postgres.properties.fullyQualifiedDomainName
output runtimePrincipalId string = runtime.properties.principalId
output migrationPrincipalId string = migrator.properties.principalId
output vnetId string = network.id
output logWorkspaceId string = workspace.id
