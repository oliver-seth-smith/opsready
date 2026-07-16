# Testing strategy and evidence

## Testing philosophy

Each layer answers a different question:

```text
source behavior -> configuration validity -> artifact behavior -> orchestrator behavior
```

A passing unit suite cannot prove a Docker user, and valid YAML cannot prove a rollout.
OpsReady therefore keeps tests close to the claim they support and reuses the same HTTP
smoke contract across native, container, and Kubernetes paths.

## Local test layers

### Unit and in-process HTTP integration

```bash
make unit
```

The standard-library `unittest` suite needs no test framework. It covers:

- default and explicit environment configuration;
- invalid boolean, numeric, range, text, and log-level boundaries;
- thread-safe counters, cumulative histogram buckets, gauges, escaping, and idle drain;
- liveness/readiness, status, root discovery, work, metrics, and not-found routes;
- HEAD, unsupported methods, and fixed-cardinality method labels;
- raw HTTP body-desynchronization rejection and keep-alive drain behavior;
- runtime port-zero rejection and a clear main-thread CLI contract;
- request-ID acceptance/replacement and defensive headers;
- disabled/enabled failure injection and bounded delay validation;
- readiness state during graceful shutdown;
- structured access log shape and safe error responses.

HTTP tests bind loopback on port zero, so they are deterministic and can run in parallel
with other developer services. They make no external connection.

### Repository lint

```bash
make lint
```

This compiles Python, parses every shell script with `bash -n`, checks UTF-8/final
newlines/trailing whitespace/tab policy/line length, verifies script executable bits,
detects obvious high-signal credential forms, and checks relative Markdown links.

It is intentionally small and deterministic. CI adds ShellCheck and Hadolint rather
than reimplementing their deeper analysis locally.

### Configuration and policy validation

```bash
make validate
```

The validator parses all YAML and JSON, then enforces project-specific assertions:

- required documentation and workflow assets exist;
- the Compose application is read-only, drops capabilities, uses no-new-privileges,
  and has the correct health route;
- monitoring images have explicit non-latest versions;
- all required Kubernetes kinds exist;
- container/pod security contexts, probes, resources, and token policy are present;
- NetworkPolicy governs ingress and egress;
- production does not enable failure injection;
- every Prometheus alert has a runbook;
- Grafana contains a useful provisioned dashboard.

Generic schema validation cannot encode all of these project decisions. Conversely,
the custom validator does not replace kubeconform/promtool/amtool, which run in CI.

### Native lifecycle integration

```bash
make integration
```

This starts a real background process, polls readiness, and verifies:

1. liveness JSON;
2. readiness JSON;
3. status identity and request header path;
4. a bounded work operation;
5. expected Prometheus families;
6. a structured 404 negative path;
7. SIGTERM cleanup and PID-file removal.

The cleanup trap runs even if smoke verification fails.

## Container acceptance

CI builds a uniquely tagged image and starts it with the same restrictions used in
deployment: read-only root, bounded tmpfs, all capabilities dropped, and
no-new-privileges. It waits on readiness and invokes `scripts/smoke-test.sh`.

This catches packaging mistakes such as missing modules, root filesystem writes,
incorrect port/probe paths, and runtime user assumptions. Trivy then fails on known
fixed critical vulnerabilities and Anchore Syft produces SPDX inventory evidence.

When Docker is installed, reproduce the functional portion with:

```bash
docker build -t opsready:test .
docker run --detach --name opsready-test --read-only --tmpfs /tmp \
  --cap-drop ALL --security-opt no-new-privileges -p 8080:8080 opsready:test
trap 'docker rm -f opsready-test' EXIT
./scripts/wait-for-http.sh http://127.0.0.1:8080/health/ready
make verify
```

## Configuration specialist tests

CI uses versioned tools:

- `docker compose config --quiet` for interpolation and Compose model validation;
- Hadolint for Dockerfile policy;
- ShellCheck for shell data/quoting/control-flow issues;
- promtool for Prometheus config and expressions;
- amtool for Alertmanager routing syntax;
- `kubectl kustomize` for both final environment renderings;
- kubeconform strict schemas for rendered Kubernetes objects.

A raw YAML parser proves syntax only. These checks understand the consuming system.

## Kubernetes end-to-end and resilience

The container job exports its already smoke-tested, scanned image as an immutable
workflow artifact. The final CI job downloads that exact image, retags it only for the
local dev overlay, loads it into a disposable multi-node kind cluster, waits for
rollout, port-forwards the Service, and runs the common smoke suite. It never rebuilds
source between security verification and deployment verification.

It then runs `scripts/resilience-test.sh`, which:

1. waits for the HPA minimum of two ready, non-terminating pods;
2. records every ready pod UID and deletes one selected pod;
3. waits for that object to disappear, excluding terminating pods from success;
4. uses one two-minute deadline covering deletion and replacement, requiring two ready
   pods plus a previously unseen UID.

This is a failure-path test, not a manifest dry run. It proves the selector, replica,
probe, image, Service, and controller behavior work together.

## Operational test

With Compose running:

```bash
make failure-demo
```

The load generator returns machine-readable summaries and fails if observed HTTP
statuses differ from the phase expectation. A reviewer should confirm dashboard
signals, alert state/runbook link, and a passing post-incident `make verify`.

The tool is bounded to 100,000 requests and 500 threads, defaults much lower, has per-
request timeouts, and requires an explicit path. It is not authorized for third-party
or production targets without owner approval.

## Test matrix

| Claim | Test | Local minimal host | CI |
|---|---|---:|---:|
| config rejects unsafe values | unit | yes | yes, 3 Python versions |
| endpoints/metrics/logs work | in-process HTTP | yes | yes |
| deploy and graceful cleanup | native integration | yes | yes through components |
| YAML/JSON and project policy | validator | yes | yes |
| shell/Docker/prom config semantics | specialist lint | optional tools | yes |
| image runs hardened | container smoke | Docker required | yes |
| no known fixed critical image issue | Trivy | optional | yes |
| software inventory exists | SPDX generation | optional | yes |
| overlays are valid Kubernetes | render + kubeconform | kubectl optional | yes |
| rollout and Service work | kind E2E | Docker/kind required | yes |
| one-pod loss recovers | resilience test | Docker/kind required | yes |
| alerts/dashboard reflect faults | incident demonstration | Docker required | manual evidence |

## What is not claimed

- The bounded generator is not a capacity benchmark.
- kind does not test a managed control plane, zones, ingress, or cloud identity.
- no state means there is no backup/restore test.
- local Alertmanager routing does not prove a human paging integration.
- vulnerability scanning is point-in-time evidence, not proof of absence.
- the lab does not test TLS, authentication, or an internet-facing threat boundary.

## Adding a change safely

For a route/config/metric change:

1. write or update a failure-path unit test;
2. update the common smoke test if the public health contract changes;
3. update metric dashboard/rules/runbook together;
4. update base and overlays without duplicating resources;
5. run `make check && make integration`;
6. run the Compose incident demo for telemetry changes;
7. run kind for probe, security-context, resource, or rollout changes;
8. document residual risk and rollback in the pull request template.
