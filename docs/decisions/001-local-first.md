# ADR 001: Make the project local-first

- Status: Accepted
- Date: 2026-07-15

## Context

OpsReady is a DevOps portfolio project and incident-response lab. Its primary audience
must be able to clone it, understand it, and exercise its delivery and reliability
controls without owning a cloud account, configuring billing, or receiving credentials.

A cloud-only demonstration would introduce several sources of failure unrelated to the
skills being demonstrated: account policy, region availability, quota, cost, DNS,
credential expiry, and provider-specific cleanup. It would also make reviewers trust
screenshots or a hosted environment instead of reproducing the result.

The project still needs more than a single foreground process. It must demonstrate a
container build, service orchestration, metrics, alerts, dashboards, Kubernetes rollout
behavior, and recovery procedures. Different reviewers also have different local tool
sets, so one mandatory heavyweight path would be unnecessarily exclusionary.

## Decision

OpsReady uses three progressively richer local execution paths:

1. Python 3.11 or newer runs the dependency-free source and test suite directly. This is
   the lowest-cost verification path.
2. Docker Compose is the reference end-to-end deployment. It starts the app,
   Prometheus, Alertmanager, and Grafana with loopback-only host ports.
3. kind plus Kustomize is the production-like deployment exercise. It validates probes,
   rolling updates, security contexts, resources, disruption policy, autoscaling
   configuration, and pod replacement without an external cluster.

The Makefile and scripts expose the workflows rather than requiring reviewers to
memorize implementation commands. `make doctor` reports missing prerequisites without
installing or changing the host. The direct application path remains usable when Docker
or Kubernetes tooling is absent.

The local workflow does not require secrets. Compose ports bind to `127.0.0.1`, and the
kind workload uses a `ClusterIP` Service accessed through an explicit port-forward. A
tag-triggered GitHub release pipeline may publish and sign an image, but it is an
optional project automation path, not a prerequisite for local use.

## Consequences

Positive consequences:

- Reviewers can reproduce core behavior without cloud credentials or cost.
- Failure injection and incident exercises cannot affect shared infrastructure by
  default.
- The same repository demonstrates a low-friction developer loop and a Kubernetes
  deployment model.
- Cleanup is bounded to a local process, Compose project, or disposable kind cluster.
- Operational claims can be verified through commands, metrics, and tests instead of
  screenshots.

Negative consequences and limitations:

- The lab does not prove cloud IAM, managed load balancers, managed databases,
  multi-region design, or provider networking.
- The kind cluster cannot faithfully model availability-zone or control-plane failure.
- Initial container execution requires anonymous image downloads unless images already
  exist in the local cache.
- Local resource limits and timing differ from a shared production cluster.
- Loopback-only alerting ends in the Alertmanager UI rather than a real paging service.

These are accepted scope boundaries. Documentation must not describe the local stack as
equivalent to a production cloud platform.

## Revisit

Revisit this decision when any of the following becomes true:

- the project is adopted by a real team with a funded target platform;
- cloud IAM, networking, or managed-service operation becomes a learning objective;
- an ephemeral hosted demonstration can be created and destroyed automatically with a
  hard cost ceiling;
- kind behavior materially differs from a deployment issue that must be reproduced;
- reviewers can no longer complete a meaningful core exercise with the direct or
  Compose path.

Any cloud extension should remain optional, preserve the local acceptance path, include
automated teardown, and document cost and credential boundaries.
