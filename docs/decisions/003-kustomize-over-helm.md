# ADR 003: Use Kustomize instead of Helm

- Status: Accepted
- Date: 2026-07-15

## Context

OpsReady needs Kubernetes resources for one application with two known environments:
development in kind and a production-shaped example. Most resource fields should remain
identical. The meaningful differences are namespace, image/tag policy, replica and HPA
ranges, failure-injection configuration, and scheduling constraints.

Helm would make the workload distributable as a versioned chart and could expose a
large values surface. It would also introduce a templating language, chart lifecycle,
values schema, quoting rules, and another abstraction between a reviewer and the native
Kubernetes resources. For one small application, that cost would not demonstrate a
real packaging need.

Copying complete manifests for each environment would be simple initially but would
allow probes, security controls, labels, and resource policy to drift.

## Decision

Use native Kubernetes resources in `deploy/kubernetes/base` and Kustomize overlays in
`deploy/kubernetes/overlays`:

- the base owns the Deployment, Service, ServiceAccount, generated ConfigMap, HPA,
  PodDisruptionBudget, NetworkPolicy, and Namespace;
- the development overlay targets `opsready-dev`, uses the locally loaded image, keeps
  an HPA minimum of two with a lower scaling ceiling, and permits lab failure injection;
- the production-shaped overlay targets `opsready-prod`, disables failure and delay
  injection, raises minimum capacity, and strengthens placement policy;
- `kubectl kustomize` renders reviewable YAML, and `kubectl apply -k` deploys an overlay;
- CI renders and validates both overlays before attempting a kind deployment.

Environment changes belong in overlays. Shared reliability and security controls belong
in the base. Emergency live patches must be reconciled back into source because the
next Kustomize apply is authoritative.

## Consequences

Positive consequences:

- Reviewers see ordinary Kubernetes YAML without template delimiters.
- Base changes automatically reach both environments unless intentionally patched.
- Render and apply operations use kubectl's integrated Kustomize support.
- Diffs show the exact environment-specific policy rather than a large values file.
- The repository demonstrates overlays and declarative reconciliation without claiming
  a reusable package requirement.

Negative consequences and limitations:

- There is no independently versioned or publishable chart artifact.
- Kustomize patches become awkward when many consumers need unrelated combinations.
- Overlay patch paths can depend on the base resource structure.
- Kustomize does not provide Helm hooks, release values, or built-in release history.
- Application and monitoring resources are not installed as one parameterized package.

Deployment history comes from Kubernetes Deployments and immutable image promotion, not
from Helm releases. Rollback instructions must account for the mutable `opsready:local`
tag used only in kind.

## Revisit

Revisit this decision when:

- three or more independent teams need to install OpsReady with different settings;
- the project needs a versioned artifact in a chart registry;
- users require optional components whose combinations make overlays difficult to
  maintain;
- configuration needs a supported public values contract and JSON schema;
- lifecycle hooks are justified by a real migration or installation requirement;
- patch fragility creates more risk than Helm template complexity.

If Helm is adopted, first define a narrow values contract, retain rendered-manifest
validation, keep secure defaults, and provide a migration path from existing overlays.
