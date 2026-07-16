# Architecture

## System intent

OpsReady is a production-readiness lab, not a business application or a miniature
platform team. It keeps the workload small so reviewers can inspect the controls
around it and reproduce every claim without cloud credentials.

### Quality goals, in order

1. Reproducible feedback from a clean checkout.
2. Safe failure and recovery demonstrations.
3. Observable user symptoms with actionable response guidance.
4. Least-privilege runtime and delivery defaults.
5. Portability from a native process to a container and Kubernetes.
6. Honest, documented boundaries where production needs organization context.

### Non-goals

- inventing a realistic business domain;
- operating a database, queue, service mesh, or GitOps control plane;
- provisioning a paid cloud account;
- replacing an organization's ingress, identity, secrets, logs, or paging platform;
- claiming laptop kind behavior is equivalent to a multi-zone managed cluster.

## Context and containers

```mermaid
C4Context
  title OpsReady system context
  Person(caller, "Caller", "Developer, smoke test, or synthetic workload")
  Person(operator, "Operator", "Reviews telemetry and follows runbooks")
  System(opsready, "OpsReady", "Stateless instrumented HTTP workload")
  System_Ext(prom, "Prometheus", "Scrapes metrics and evaluates rules")
  System_Ext(grafana, "Grafana", "Queries Prometheus and renders dashboard")
  System_Ext(alertmanager, "Alertmanager", "Groups and routes alerts")
  Rel(caller, opsready, "HTTP", "JSON")
  Rel(prom, opsready, "Scrape", "Prometheus text")
  Rel(grafana, prom, "Query", "PromQL")
  Rel(prom, alertmanager, "Notify", "Alert API")
  Rel(operator, grafana, "Investigate", "HTTP")
  Rel(operator, alertmanager, "Acknowledge/silence", "HTTP")
```

The native, Compose, and Kubernetes paths run the same Python package. Deployment
configuration changes environment metadata and whether controlled fault injection is
allowed; it does not fork application source.

## Request lifecycle

```mermaid
sequenceDiagram
  participant C as Caller
  participant H as HTTP handler
  participant M as Metrics registry
  participant L as JSON logger
  C->>H: GET /api/v1/work + optional X-Request-ID
  H->>H: validate/generate bounded request ID
  H->>M: increment inflight
  H->>H: normalize route and validate query
  H-->>C: JSON response + security headers + request ID
  H->>M: record status and duration histogram
  H->>M: decrement inflight
  H->>L: one structured access event
```

Metric labels contain a fixed HTTP method, normalized route, and status code. They do
not contain hostnames supplied by callers, raw URLs, query strings, or request IDs.
This is a deliberate cardinality and data-leak boundary.

## Process lifecycle

```mermaid
stateDiagram-v2
  [*] --> Configuring
  Configuring --> Failed: invalid OPSREADY_* value
  Configuring --> Serving: bind succeeds
  Serving --> Ready: startup complete
  Ready --> Draining: SIGTERM or SIGINT
  Draining --> Stopped: HTTP server shutdown
  Failed --> [*]
  Stopped --> [*]
```

`/health/live` reports whether the process and HTTP loop are alive. `/health/ready`
reports whether new work should be routed to the instance. During termination,
readiness changes before shutdown. Kubernetes also runs a short pre-stop delay so
endpoint propagation can occur before the process exits.

## Deployment views

### Native

The local wrapper creates `.runtime/opsready.pid` and `.runtime/opsready.log`, polls
readiness, and never elevates privilege. It exists for fast acceptance, not process
supervision.

### Compose

```mermaid
flowchart TD
  Host[localhost ports] --> App[app :8080]
  Host --> Grafana[grafana :3000]
  Host --> Prom[prometheus :9090]
  Host --> AM[alertmanager :9093]
  Host --> Runbooks[runbooks :8001]
  Prom -->|15 s scrape| App
  Grafana --> Prom
  Prom --> AM
  AM -. runbook URL .-> Runbooks
  App -. JSON stdout .-> Engine[container log driver]
  Prom --> PV[(prometheus-data)]
  Grafana --> GV[(grafana-data)]
  AM --> AV[(alertmanager-data)]
```

All components share only the `observability` bridge. Configuration mounts are
read-only and mutable state has named volumes. Host port exposure is for local use;
it is not an ingress design.

### Kubernetes

The Service selects interchangeable pods. Deployment provides rollout and replacement;
HPA changes replica count; PDB limits voluntary disruption; NetworkPolicy restricts
traffic; a Kustomize content-hashed ConfigMap holds non-secret settings and changes its
generated name to trigger rollout when configuration changes. There is no Secret object
because the service consumes no secret.

The development HPA keeps at least two replicas so the recovery drill is meaningful;
development lowers the autoscaling ceiling and enables explicitly requested injection.
Production raises the minimum and disables injection. See
[Kubernetes](KUBERNETES.md) for controller interactions and caveats.

## Configuration contract

Configuration is immutable for a process lifetime. This avoids ambiguous partial
reloads; a Deployment rollout applies changes consistently.

| Variable | Purpose | Safe behavior |
|---|---|---|
| `OPSREADY_HOST` | bind interface | native defaults to loopback; containers set `0.0.0.0` |
| `OPSREADY_PORT` | listener port | integer in valid TCP range |
| `OPSREADY_LOG_LEVEL` | structured event threshold | fixed recognized level set |
| `OPSREADY_SERVICE_NAME` | identity label/status value | bounded startup value |
| `OPSREADY_ENVIRONMENT` | build/status context | non-secret metadata |
| `OPSREADY_VERSION` | artifact version | exposed as bounded build metric |
| `OPSREADY_SHUTDOWN_TIMEOUT_SECONDS` | drain limit | bounded; orchestrator grace exceeds it |
| `OPSREADY_MAX_DELAY_MS` | maximum synthetic latency | hard upper bound |
| `OPSREADY_ENABLE_FAILURE_INJECTION` | error gate | false by default and in production |

## Failure-mode analysis

| Failure | User symptom | Detection | Automated behavior | Operator action |
|---|---|---|---|---|
| process exits | connection failure/5xx upstream | target down, pod status | Compose restart or Deployment replacement | inspect previous logs and events |
| readiness false | instance removed from routing | readiness metric/probe | Service stops new pod traffic | follow not-ready runbook |
| elevated 5xx | failed work response | error-ratio alert | no unsafe automatic rollback | compare version and roll back if correlated |
| high latency | slow work response | p95 histogram alert | HPA may scale on CPU or memory | check saturation/injection/downstream context |
| bad image | rollout stalls | rollout status/probes | old pods remain due maxUnavailable=0 | `rollout undo` to known digest |
| one pod/node lost | reduced redundancy | pod status/target count | Deployment recreates; spread influences placement | verify desired/available replicas |
| voluntary disruption | eviction request | PDB/controller events | PDB preserves availability floor | schedule or increase capacity |
| monitoring down | absent dashboard/alerts | Prometheus self-health/external monitor | component restart in Compose | restore monitoring; do not infer app outage |
| registry unavailable | new pod cannot pull | ImagePullBackOff events | existing pods continue | restore registry/cache or use approved digest mirror |

## Reliability model

The workload is stateless and idempotent for GET requests. Its recovery point objective
is therefore not applicable: there is no application data to lose. Deployment recovery
target for a single pod is two minutes in the lab, enforced by rollout/resilience test
timeouts. Monitoring volumes are disposable local evidence, not production records.

High availability has layers:

- replicas remove a single-process failure from the request path;
- topology spread reduces correlated placement where topology labels exist;
- probes prevent a started-but-unready pod from receiving traffic;
- zero-unavailable rollout preserves old capacity until new readiness succeeds;
- PDB protects planned maintenance, while Deployment handles unplanned loss;
- HPA defines CPU and memory scaling but requires Metrics Server and real capacity validation.

Deployment manifests omit `spec.replicas`, leaving the HPA as the sole declarative owner
so a normal reapply cannot erase an autoscaling decision.

## Trust boundaries

1. **Caller to service:** untrusted headers, route, and query values cross into the
   HTTP handler. Validation, bounded values, no request bodies, and safe logging apply.
2. **Prometheus to service:** metrics are unauthenticated on the local network. Network
   policy limits the intended cluster path; production should use platform controls.
3. **Developer to container engine/cluster:** both tools are privileged administrative
   boundaries. Scripts avoid hidden installation or credential mutation.
4. **CI to registry:** only the tag workflow receives package write and OIDC token
   permissions. Pull-request jobs cannot publish.
5. **Registry to runtime:** digest selection, provenance, Cosign signature, and admission
   policy form the production verification path; admission is organization-owned.

The full threat analysis is in [Security](SECURITY.md).

## Capacity and scaling assumptions

The application uses a threaded standard-library server. CPU/memory requests are
initial hypotheses for a demonstration, not measurements. Before production:

1. run representative load in an isolated environment;
2. observe CPU, memory, thread, latency, and error saturation;
3. choose requests near normal high-percentile use, limits above safe burst use;
4. validate HPA behavior and scale-down stabilization;
5. test at zone/node failure boundaries;
6. set load-balancer and client timeouts from the latency budget.

## Evolution triggers

Adopt a framework/ASGI server when business routes, request bodies, authentication,
or maintained protocol behavior enter scope. Adopt Helm when the workload is packaged
for many independent teams with a stable values API. Adopt Terraform when real cloud
resources and remote-state ownership exist. Adopt GitOps when a shared persistent
cluster and reconciliation ownership exist. Add centralized logs when retention,
cross-instance search, and access policy requirements are defined.

These triggers keep today's design small without presenting it as universally ideal.
