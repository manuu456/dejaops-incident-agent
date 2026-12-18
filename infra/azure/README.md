# DéjàOps Azure internal pilot deployment

The infrastructure template provisions a private virtual network, internal Azure Container Apps environment, private PostgreSQL Flexible Server and DNS, Log Analytics, and separate application and migration identities. The application image serves the dashboard and API from one HTTPS origin. Use this isolated training/pilot deployment with approved staging resources.

The template has two independent application gates. `deployApplication=false` creates the infrastructure only. After the database, image and identities are ready, deploy with `deployApplication=true` and `enablePilotIngress=false`. This creates the internal app, Easy Auth configuration and an on-demand database migration job. Only enable pilot ingress after the migration succeeds and the authentication configuration passes inspection. The Container Apps environment is always internal regardless of the ingress flag.

## Prerequisites

1. Obtain an approved Azure tenant, resource group, region, address space and private network access (VPN or peered network). Confirm available service quotas and PostgreSQL SKU for that region.
2. Create or select an existing RBAC-enabled Key Vault and Azure Container Registry. Configure registry and vault network policy so the Container Apps environment can reach both.
3. Register a single-tenant Entra web application with web callback `https://<dashboard-origin-host>/.auth/login/aad/callback`. Require user assignment on its enterprise application, define and assign the exact app roles `DejaOps.Admin`, `DejaOps.Operator` and `DejaOps.Viewer`, and configure the pilot's approved Conditional Access and MFA policies. Do this before enabling pilot ingress.
4. Build the production image from the repository root. Publish it to the approved registry as `dejaops`, and pin its immutable `sha256:…` digest in the template. Check the image with the organization’s vulnerability scanner before deployment.

```powershell
docker build -f docker/production.Dockerfile -t dejaops:staging .
az bicep build --file infra/azure/main.bicep
```

Use a secure deployment parameter mechanism for the database administrator password. Do not place plaintext credentials in tracked Bicep parameter files, shell history, deployment outputs, or application logs. Validate the deployment inputs and run an approved Azure Resource Manager what-if before any resource changes.

## Staged provisioning and privileges

After infrastructure-only deployment, grant the runtime and migration managed identities ACR pull access to the registry or its narrowed repository scope. Grant the runtime identity Key Vault Secrets User access only to the runtime database and Entra client secrets (and the optional approved LLM provider key). Grant the migration identity access only to its migration database secret.

From a trusted private network client, create separate PostgreSQL roles for migration/schema ownership and runtime operations. Grant the runtime role CONNECT, USAGE on the application schema, SELECT/INSERT/UPDATE/DELETE on application tables, and USAGE/SELECT on sequences. Configure default privileges for future tables and sequences created by the migration role. Keep the roles and database credentials scoped to this database, and restrict owner/DDL privileges to the migrator.

Store the complete runtime and migration SQLAlchemy connection strings in the corresponding Key Vault secrets. Use the returned PostgreSQL FQDN and TLS verification (`sslmode=verify-full` with the approved CA configured in the connection). URL-encode credentials. The image does not create database tables when `SCHEMA_AUTO_CREATE=false`.

The deployment sets `AZURE_PILOT=true`. The application refuses startup if demo mode or automatic schema creation is enabled, Entra settings are incomplete, PostgreSQL is configured without certificate and hostname validation, or the dashboard origin is missing or unsuitable.

Configure `azureMonitorMappings` with the pilot service owner’s allowlisted resources. Grant the runtime identity Monitoring Reader on exactly the approved resources and workspace query permissions if the connector needs Logs. Leave `azureMonitorEnabled=false` until the mappings and permissions are validated. Configure the LLM provider explicitly and only after the organization's data-sharing approval.

Hindsight is disabled in the supplied deployment. If approved later, configure its API and bank variables through Key Vault references, and schedule `python -m backend.app.memory_worker` every minute as a separate Container Apps job with the same immutable image, approved Hindsight configuration, and a database identity authorized to update the outbox. Use a single active execution and alert on persistent delivery failures. Confirm the destination and retention policy before enabling it.

Deploy application with pilot ingress disabled, start and verify the migration job, and then enable pilot ingress. Easy Auth must be enabled, configured for the expected tenant and audience, and enforce authentication on all public application routes. Do not publish a secondary service address or direct backend port. The health probes target the container directly.

```powershell
az containerapp job start --name <prefix>-migration --resource-group <group>
az containerapp job execution list --name <prefix>-migration --resource-group <group> --output table
```

Concurrent migration job starts are prohibited during release; wait for a single successful execution. The migration will create a clean schema or version compatible legacy records. Incompatible legacy schemas fail pending reconciliation. Take a verified database backup before upgrades. Run `alembic check` from a trusted deployment job or client to identify schema drift.

## Azure release verification

Record the deployment revision and image digest, migration execution status, and these checks:

- No public IP or public database access. The dashboard resolves privately and responds on HTTPS only from the approved network.
- A user without a required Entra role is denied access; assigned admin/operator/viewer accounts receive exactly their roles. The API rejects unauthenticated requests and untrusted origins.
- `/api/ready` succeeds from an authenticated approved connection. A controlled database outage makes readiness fail, and recovery restores readiness. Alert on repetitive failed queries and unhealthy replicas.
- Create an incident and verify Azure Monitor evidence provenance, an unavailable/stale telemetry case, manual resolution, and audit history.
- Validate model provider success, provider timeout/unavailability, and redaction using approved synthetic inputs. No sensitive provider request content may appear in logs.
- Supply the approved `alertActionGroupId` to deploy database CPU/storage alerts, then configure alerts for unhealthy replicas, new application errors, database connections, and unexpected restart or authentication failure patterns. Send a controlled test alert.
- Verify a point-in-time restore to a separate server, inspect representative restored incidents, and rehearse rollback to the previous immutable image after confirming schema compatibility. The baseline deliberately disallows destructive downgrade.

Single-replica operation is deliberate for pilot validation with the current synchronous workflow and process-local throttling. Multi-replica production requires shared throttling, concurrency validation and operational load testing. Production data must not be introduced until all release checks are signed off.

## References

- [Container Apps internal VNet integration](https://learn.microsoft.com/en-us/azure/container-apps/vnet-custom)
- [Container Apps Key Vault secret references](https://learn.microsoft.com/en-us/azure/container-apps/manage-secrets)
- [Container Apps authentication ARM configuration](https://learn.microsoft.com/en-us/azure/templates/microsoft.app/2025-01-01/containerapps/authconfigs)
- [PostgreSQL Flexible Server private networking](https://learn.microsoft.com/en-us/azure/postgresql/network/concepts-networking-private)
