# ADR 004: Exclude tools that do not serve the local learning objective

- Status: Accepted
- Date: 2026-07-15

## Context

Portfolio projects often accumulate recognizable tools without a problem that requires
them. A local stack could be wrapped in Terraform, continuously reconciled by a GitOps
controller, connected through a service mesh, backed by a database, and instrumented
with separate log and trace clusters. Each addition creates installation, security,
resource, upgrade, and documentation obligations.

OpsReady's objective is narrower: prove that a candidate can automate a build, package a
service, deploy it safely, observe service-level symptoms, respond through runbooks,
secure the workload, validate changes in CI, and explain tradeoffs. Unnecessary
components would reduce the chance that the complete project remains understandable and
reproducible on a laptop.

## Decision

The core project intentionally excludes the following:

- **Terraform or OpenTofu for local containers.** Compose and Kustomize already own the
  relevant lifecycle. A Docker provider would duplicate state and require provider
  downloads without demonstrating cloud infrastructure.
- **Argo CD or Flux.** A disposable local cluster does not need an always-running
  reconciliation control plane. CI renders and deploys to an ephemeral kind cluster,
  while source remains the declared configuration.
- **A service mesh and ingress controller.** One HTTP service has no service-to-service
  routing, mutual-TLS, or traffic-splitting requirement. Loopback ports and an explicit
  port-forward keep exposure understandable.
- **A stateful database, queue, or cache.** The lab workload is intentionally stateless so
  rollout, pod deletion, and rollback tests are deterministic. No fake persistence
  requirement will be invented to showcase another container.
- **A centralized log cluster.** The application emits one-line JSON to stdout, and the
  platform supplies collection boundaries. Local responders use Compose or kubectl
  logs. Running Loki solely for a dashboard panel would add more operational surface
  than incident value.
- **A tracing backend.** There is no distributed request path. Request IDs, structured
  logs, metrics, and histograms cover the current diagnosis needs.
- **A cloud secret manager and external pager.** The core runtime has no application
  secrets, ports bind locally, and Alertmanager retains alerts in its UI. Real receiver
  credentials must not be fabricated or committed.
- **Cloud infrastructure and managed Kubernetes.** These remain optional future
  extensions under the local-first decision.

The project does include controls with a demonstrated purpose: a multi-stage container,
Compose observability, Prometheus alerts, Grafana dashboards, Kustomize overlays,
Kubernetes probes and security policy, CI validation, SBOM/provenance generation, image
signing, load generation, failure injection, resilience tests, and symptom-first
runbooks.

## Consequences

Positive consequences:

- The supported paths fit on a developer laptop and can be understood end to end.
- Every running component participates in a documented test or response workflow.
- There are fewer supply-chain, privilege, port, and resource-consumption risks.
- Documentation can explain actual behavior instead of presenting unverified tool
  configuration.
- The project demonstrates engineering judgment and scope control as well as tool use.

Negative consequences and limitations:

- The portfolio does not directly demonstrate provider APIs, remote state, GitOps
  reconciliation, mesh policy, database operations, log queries, or distributed traces.
- Alert delivery stops at a local UI; it does not measure real paging latency.
- Stateless operation avoids backup, restore, and migration concerns.
- Kubernetes access is direct rather than protected by a real organizational identity
  and admission stack.
- Some hiring rubrics based only on tool keywords may not credit deliberately excluded
  technology.

These limitations must be stated plainly. An exclusion is not a claim that the tool has
no value; it means the current architecture has no credible requirement for it.

## Revisit

Evaluate each excluded capability independently when its trigger appears:

- add Terraform/OpenTofu when real cloud resources and remote state need ownership;
- add GitOps when a persistent shared cluster needs drift reconciliation and promotion;
- add a mesh when multiple services require identity, encryption, or controlled traffic
  shifting;
- add a datastore when a real stateful use case includes migration, backup, restore, and
  recovery objectives;
- add centralized logs when multiple replicas or retention requirements make direct logs
  insufficient;
- add tracing when requests cross service boundaries and metrics cannot localize delay;
- add secret management and paging when an authorized external environment and receiver
  exist.

Any extension must add an acceptance test, security analysis, operating procedure,
resource budget, cleanup path, and documentation. It must not break the credential-free
local core.
