param domain string
param staticIp string
param vnetId string

resource zone 'Microsoft.Network/privateDnsZones@2020-06-01' = {
  name: domain
  location: 'global'
}

resource link 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = {
  parent: zone
  name: 'pilot'
  location: 'global'
  properties: { virtualNetwork: { id: vnetId }, registrationEnabled: false }
}

resource records 'Microsoft.Network/privateDnsZones/A@2020-06-01' = [for recordName in ['*', '@']: {
  parent: zone
  name: recordName
  properties: { ttl: 60, aRecords: [{ ipv4Address: staticIp }] }
}]
