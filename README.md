# OpsReady

OpsReady is a local-first production-readiness lab: a deliberately small HTTP
service surrounded by the engineering needed to build, test, observe, secure,
deploy, break, recover, and release it safely.

The application is intentionally not the impressive part. The evidence is:

- one-command local deployment and cleanup with no runtime packages;
- deterministic unit, HTTP, negative-path, and lifecycle tests;
- a non-root, read-only, capability-free container;
- Prometheus metrics, a provisioned Grafana dashboard, actionable alerts, and SLOs;
- Kustomize dev/prod overlays with probes, resources, autoscaling, disruption control,
  default-deny networking, and a tested pod-loss exercise;
- CI that builds the image, creates an SBOM, scans it, deploys it to kind, and proves recovery;
- a tag-only release pipeline that publishes and keylessly signs one multi-platform digest;
- runbooks, a threat model, ADRs, rollback instructions, and explicit limitations.

## The 90-second quick start

Python 3.11+, `curl`, `make`, and PyYAML are the only requirements for the core path.

```bash
make bootstrap
make check
make integration
```

`make integration` starts the service on `127.0.0.1:8080`, exercises probes, API,
metrics and a negative path, then gracefully removes it. To keep it running:

```bash
make deploy
make verify
curl -s http://127.0.0.1:8080/metrics | head
make destroy
```

No package is installed and no privileged action is performed by those commands when
PyYAML is already available. If `make bootstrap` reports that PyYAML is missing, use an
isolated environment and keep it active for the checks:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.lock
PATH="$PWD/.venv/bin:$PATH" make check
PATH="$PWD/.venv/bin:$PATH" make integration
```

## Architecture

```mermaid
flowchart LR
  Dev[Developer or CI] --> Make[Makefile contract]
  Make --> Tests[Unit and policy tests]
  Make --> Image[OCI image]
  User[Caller] --> API[OpsReady API]
  API --> Logs[JSON stdout logs]
  Prom[Prometheus] -->|scrape /metrics| API
  Prom --> AM[Alertmanager]
  Grafana[Grafana] -->|PromQL| Prom
  Image --> Compose[Docker Compose]
  Image --> K8s[Kubernetes Deployment]
  K8s --> Pods[2+ hardened pods]
  Release[Tag workflow] -->|signed digest + SBOM| Registry[GHCR]
```

There are two deliberately separate deployment paths:

| Path | Purpose | Command |
|---|---|---|
| Native Python | fastest feedback and works on a minimal host | `make integration` |
| Compose | complete app + metrics + dashboard + alert demonstration | `make stack-up` |
| kind/Kubernetes | packaging, rollout, policy, autoscaling, and recovery proof | `make kind-up` |

The service is stateless, so replicas can scale horizontally and failed pods can be
replaced without data recovery. Compose owns the complete monitoring demonstration;
the kind path concentrates on deployment behavior rather than installing a second
monitoring platform.

## Run the observable stack

This path requires Docker with the Compose v2 plugin.

```bash
make stack-up
make verify
make failure-demo
```

| Interface | URL | Local credential |
|---|---|---|
| OpsReady | <http://localhost:8080> | none; bind locally only |
| Alert-linked runbooks | <http://localhost:8001> | read-only local files |
| Grafana | <http://localhost:3000> | `admin` / `opsready-local-only` |
| Prometheus | <http://localhost:9090> | none; bind locally only |
| Alertmanager | <http://localhost:9093> | none; bind locally only |

The dashboard, data source, and alert-linked runbook site are provisioned; there is no
click-ops setup and every runbook URL works locally. The incident demo generates normal,
slow, and failed operations. It affects only the explicit demo requests and returns the
service to normal immediately. Remove the stack with `make stack-down`.

## Prove Kubernetes recovery

Install Docker, `kubectl`, and `kind`, then run:

```bash
make kind-up
make resilience-test
make kind-down
```

`kind-up` builds one local image, loads that exact image into the cluster, applies
the development overlay, waits for rollout, and smoke-tests through a port-forward.
`resilience-test` deletes a running pod and fails unless the Deployment restores the
desired capacity. The production overlay is renderable with
`OVERLAY=prod make k8s-render`; publishing and selecting a registry digest is an
explicit production prerequisite.

## Service contract

| Route | Meaning |
|---|---|
| `GET /` | discoverable endpoint index |
| `GET /api/v1/status` | bounded build, environment, host, and runtime metadata |
| `GET /api/v1/work?delay_ms=20` | synthetic operation used for latency testing |
| `GET /api/v1/work?fail=true` | controlled 503, only when injection is enabled |
| `GET /health/live` | process can serve HTTP; restart signal |
| `GET /health/ready` | process should receive traffic; routing signal |
| `GET /metrics` | Prometheus text exposition with bounded labels |

Unsupported methods return `405`, unknown paths return structured `404` responses,
and unsafe delay values are rejected. Request IDs are accepted only in a bounded,
safe format or generated by the service. See [Architecture](docs/ARCHITECTURE.md)
for the full lifecycle.

## Repository tour

```text
src/opsready/                 dependency-free application and instrumentation
tests/                        unit and in-process HTTP integration tests
scripts/                      doctor, deployment, smoke, load, incident, and recovery tools
deploy/observability/         Prometheus, Alertmanager, and provisioned Grafana assets
deploy/kubernetes/            secure Kustomize base plus dev/prod overlays
deploy/kind/                  disposable three-node cluster definition
.github/workflows/            pull-request CI and tag-only signed release pipeline
docs/runbooks/                symptom-first diagnosis and recovery procedures
docs/decisions/               architectural decisions and rejected alternatives
```

The [build guide](docs/BUILD-GUIDE.md) walks through every layer with the action,
rationale, verification, rollback, and tradeoff. It is the best place to start a
technical review.

## Commands are the public interface

Run `make help` for the complete list. The key contract is:

```text
make bootstrap       report required and optional tooling
make check           lint, unit test, parse configuration, and enforce policy
make integration     deploy -> smoke test -> graceful cleanup
make stack-up        start app and observability
make failure-demo    create visible latency and availability symptoms
make kind-up         create, deploy, wait, and smoke-test Kubernetes
make resilience-test delete a pod and prove recovery
make clean           remove generated local state
```

## Design choices that matter

- **Standard library application:** zero runtime dependency drift and an offline core
  workflow. A production public API would normally use a maintained framework and
  WSGI/ASGI server; this workload exists to demonstrate operations.
- **Kustomize instead of Helm:** two overlays have small, inspectable differences.
  Templating would add abstraction without reuse at this scale.
- **Kubernetes as infrastructure as code:** it is the real infrastructure in scope.
  Terraform against local Docker would duplicate lifecycle management, while an EKS
  example could not be honestly applied or destroyed without credentials and cost.
- **No in-repo secret platform:** the lab needs no application secret. Production
  guidance describes workload identity and an external secret manager without
  committing a fake credential workflow.
- **No database:** statelessness makes scaling and fault recovery deterministic. This
  project therefore claims deployment recovery, not backup/restore experience.
- **No bundled GitOps controller or log cluster:** both are valuable in a shared
  platform, but would turn a laptop demonstration into a logo wall. JSON stdout is
  ready for a collector; metrics, alerts, and runbooks are complete in scope.

These choices are recorded in [ADRs](docs/decisions/001-local-first.md), including
what would trigger a different decision.

## Documentation

- [Build guide with step-by-step justifications](docs/BUILD-GUIDE.md)
- [Architecture and failure modes](docs/ARCHITECTURE.md)
- [Kubernetes design and rollout](docs/KUBERNETES.md)
- [CI/CD, artifact promotion, signing, and rollback](docs/CI-CD.md)
- [Observability, SLOs, alerts, and incident exercise](docs/OBSERVABILITY-AND-SLOS.md)
- [Security threat model and residual risks](docs/SECURITY.md)
- [Testing strategy and evidence](docs/TESTING.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Operational runbooks](docs/runbooks/service-down.md)

## Honest scope boundary

The native application, tests, repository policy checks, deployment lifecycle, and
smoke test run without a container runtime. Container and Kubernetes acceptance run
in CI because those tools are not implicit Python prerequisites. A real production
adoption would additionally require TLS at the edge, authenticated business routes,
a remote immutable registry, external secret management, centralized log retention,
multi-zone load testing, and organization-specific paging. Those gaps are documented
risk decisions, not hidden claims.

The project is licensed under the [MIT License](LICENSE).
