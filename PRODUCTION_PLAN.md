# DéjàOps production release plan

The launch target is an internal pilot for one organization on Microsoft Azure. Live incident decisions require independently acquired evidence. The current release candidate is for local evaluation and staging preparation.

## Audit findings

| Priority | Finding from the prototype | Release requirement |
| --- | --- | --- |
| P0 | Shared optional API key, no user identity, no per-user session and no role checks. | Login, logout, expiry, revocation and server-side authorization for every incident operation. Verify account provisioning and offboarding. |
| P0 | The simulator inferred metric values from incident text and could treat those values as confirmed evidence. | Isolate synthetic cases in demo mode. Qualify incoming telemetry by service, environment, time and provenance. Missing or stale evidence must block actionable recommendations. |
| P0 | Decisions could be posted independently of diagnostic evidence and outcomes could be replayed. | Bind each decision to one saved diagnosis, record the actor, enforce valid transitions and prove duplicate requests cannot inflate the scorecard. |
| P0 | Startup seeded data automatically, there was no versioned migration path, and the previous repository ignore rules omitted local secrets and incident databases. | Deploy versioned migrations, isolate demo fixtures, protect credentials and verify restore and rollback with representative PostgreSQL data. |
| P1 | Overview, Runbooks, notifications and Settings included controls without usable behavior. The profile showed a hard-coded operator. | Route to real operational views, show the signed-in identity and expose feature controls only when the corresponding workflow exists. |
| P1 | The incident queue loaded all records. Workflow history, vendor sync failures and production capacity lacked verification. | Add pagination, persisted history, vendor retry tracking, and staging tests for peak load and degraded dependencies. |
| P1 | Optional model and memory providers could receive incident data when configured. Pattern-based redaction covers a limited set of fields. | Approve field-level data sharing and retention with the pilot customer. Verify provider policy and disable those integrations by default for the pilot. |

## Execution order and owners

| Phase | Accountable owner | Work and acceptance evidence |
| --- | --- | --- |
| 1. Access and UI | Backend + frontend, QA sign-off | Provision an administrator. Authenticate through the dashboard, open Overview, use Incidents and resolved history, and log out. Test expired sessions and verify that viewers cannot mutate data. |
| 2. Evidence and incident integrity | Backend, architect sign-off | Connect an approved read-only telemetry source, validate freshness, persist source and query time, and make approval and resolution transactional. Test missing evidence, simultaneous claims, retries and outcome idempotency. |
| 3. Deployment and operations | Architect, backend + QA support | Introduce PostgreSQL migration and rollback procedures, same-origin TLS ingress, managed secrets, readiness checks, structured monitoring, backup restoration and alert routing. Exercise these on staging. |
| 4. End-to-end release validation | QA, architect accountable | Run browser flows for all three roles, a PostgreSQL migration from an existing database, accessibility checks, load and failure cases, and a rollback drill. Document each result. Use OWASP ASVS as the verification baseline. |
| 5. Customer pilot | Sales engineering, QA + architect approval | Run onboarding with synthetic data, collect and document data-source and SSO requirements, set support and escalation expectations, and get agreed success measures before enabling real incident traffic. |

The architect owns dependency order, interface decisions and the go/no-go checklist. Backend owns API integrity and telemetry. Frontend owns feature completeness, permissions feedback and accessible recovery states. QA owns independent verification and blocks release on unresolved P0 failures. Sales engineering owns pilot setup, scope and feedback, with release claims backed by QA evidence.

### Release decisions to record

- Choose the pilot hosting environment and telemetry connector. The connector needs a service-to-resource mapping and credentials restricted to telemetry reads.
- Define human-led resolution for incidents where the system cannot make a recommendation. Capture the operator’s confirmed outcome separately from approval of an automated recommendation.
- Agree on SSO and MFA requirements, account recovery, offboarding, and credential ownership before onboarding pilot users.
- Set uptime and recovery targets with the deployment owner. Record backup, restore, migration and rollback results against those targets.

### Proposed Azure deployment

1. Confirm the tenant, subscription, region, network access and pilot service owner. Use a separate staging resource group and synthetic incidents.
2. Serve the dashboard and FastAPI under one HTTPS origin. Use an internal Azure Container Apps environment where the organization’s network design permits it. Route browser API requests through the same origin and keep the database private.
3. Provision Azure Database for PostgreSQL Flexible Server. Run a versioned migration job before deployment, rehearse a point-in-time restore to a separate server, and test application rollback against a compatible schema.
4. Use Azure Key Vault and managed identity for runtime secrets. Use Microsoft Entra ID as the proposed pilot identity provider and map approved groups to app roles. Test MFA enforcement and account offboarding in staging.
5. Connect one pilot service to Azure Monitor or its Log Analytics workspace. Confirm actual metric names, time windows, resource IDs, units and thresholds with the service owner. Query only approved resources using a read-only identity. Store the resource reference, observation time, result and decision in the audit trail.
6. Run pilot acceptance with operations and QA. Alert on failed diagnosis jobs, stale telemetry, database health and failed sign-ins. Open internal access after the release gates pass.

[Azure Container Apps managed identity](https://learn.microsoft.com/en-us/azure/container-apps/managed-identity)

## Pilot handoff

- Start with one approved service and one organization. Confirm the customer’s identity provider, telemetry source, data region and retention needs before staging setup.
- Demo login, active incidents, a verified historical match, an unsupported diagnosis and the decision audit trail. Label all synthetic telemetry.
- Measure time to collect usable evidence, how often recommendations cite valid telemetry, and how often operators accept or reject them. Agree on targets and baseline each measure before launch.
- Release requires authenticated browser flows, a verified real telemetry path, a tested PostgreSQL restore and rollback, customer data approval, and named on-call ownership.

## Current execution status

- Phase 1 implemented locally. Familiar login remains available for development; the Azure deployment uses Entra roles and authenticated ingress. Role-claim validation is covered by local contract tests, and the actual tenant sign-in and MFA remain staging checks.
- Phase 2 implemented in code. Azure Monitor readings include resource and observation provenance. Stale readings block approval and subsequent approved outcome recording. Real service mappings and monitoring identity still require Azure access. Groq has been verified on synthetic reports, and early triage defaults to local rules.
- Phase 3 deployment artifacts implemented. The private Azure Bicep template, same-origin production image, baseline and memory-delivery migrations, schema readiness checks, Hindsight outbox and retry worker are available. Bicep compilation and migrations against disposable PostgreSQL 16 are verified. Azure deployment, recovery rehearsal, shared throttling and alert delivery remain gates.
- Phase 4 local regression and browser smoke verification performed. The PostgreSQL CI job commands passed locally against the same service image. Hosted CI and Azure staging verification remain open.
- Phase 5 scoped to a single-organization Azure pilot. Customer onboarding and pilot evaluation require an approved Azure tenant and confirmed pilot service.

The user selected Groq for open-weight model inference and confirmed Azure access is not yet available. The local development environment can continue using mock Azure responses and synthetic incidents. The deployment runbook is in [infra/azure/README.md](infra/azure/README.md).

### Verification to close before pilot release

1. Publish the workflow on an approved branch and verify the hosted GitHub Actions run. Local PostgreSQL 16 passed the initial migration, repeated upgrade, schema drift check and concurrent-resolution test.
2. Run Azure template what-if against an approved subscription. Confirm HTTPS ingress, private DNS, Entra role assignment, MFA and account removal.
3. Verify fresh and stale telemetry against the first authorized service. Confirm identity permissions and the configured metric and threshold with its owner.
4. Evaluate initial and follow-up triage on a separate holdout set with incomplete or conflicting observations. The earlier replays used authored synthetic findings. Confirm that operators find the suggested checks useful on an approved pilot service.
5. Validate alert delivery, a point-in-time database restore, revision rollback and the agreed pilot load before approving release.

[OWASP Application Security Verification Standard](https://devguide.owasp.org/en/03-requirements/05-asvs/)
