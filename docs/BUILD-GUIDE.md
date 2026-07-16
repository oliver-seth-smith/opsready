# Build guide: from an empty directory to OpsReady

This guide explains how each project layer was built and, more importantly, why it
exists. Every step uses the same review structure: goal, action, reasoning,
verification, failure/rollback, and tradeoff. Commands run from the repository root.

## Step 0: define the outcome before selecting tools

### Goal

Demonstrate that a small service can be delivered and operated responsibly on a
laptop and in CI. The success criterion is evidence of repeatability, observability,
security, rollout behavior, and recovery—not the number of product logos in a diagram.

### Action

The project establishes these acceptance paths:

```text
make bootstrap     prerequisite evidence
make check         source, test, config, and policy evidence
make integration   native deploy/verify/destroy evidence
make stack-up      observable container stack
make kind-up       Kubernetes deployment evidence
make failure-demo  operational diagnosis evidence
```

The supported core is Linux/macOS with Python 3.11+, `curl`, Make, and PyYAML. Docker,
kind, and kubectl are capability-specific prerequisites, so `make bootstrap` reports
them as optional rather than failing the core workflow.

### Why this choice

A fresh-clone path is the first thing a reviewer can trust or disprove. The Makefile
is a thin, discoverable interface over scripts; it does not hide platform logic.
Scripts use strict shell mode and calculate the repository root from their own
location so they do not depend on the caller's current directory.

### Verification

```bash
make help
make bootstrap
```

Expected: the doctor prints one line per capability, exits zero when core tools are
present, and labels missing container/Kubernetes tools as optional.

### Failure and rollback

The doctor never installs software. If PyYAML is missing, create an isolated virtual
environment:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.lock
PATH="$PWD/.venv/bin:$PATH" make check
```

Remove it with `rm -rf .venv`; it is ignored by Git.

### Tradeoff

Make is broadly available and readable, but it is not a cross-platform task runner
for native Windows. WSL or a containerized development environment would be the next
portability step if Windows were a requirement.

## Step 1: build an operable workload, not a product demo

### Goal

Create a deterministic service with the operational behaviors that deployment and
monitoring systems need: probes, metrics, structured logs, bounded configuration,
request correlation, failure injection, and graceful termination.

### Action

`src/opsready` implements a Python standard-library HTTP service. Its stable routes
are listed in the [README](../README.md). Configuration is read once at startup from
explicit `OPSREADY_*` variables and invalid values stop startup with a useful error.

Run it in the foreground:

```bash
make run
```

In a second terminal:

```bash
curl -i http://127.0.0.1:8080/health/ready
curl -s http://127.0.0.1:8080/api/v1/status | python3 -m json.tool
curl -s http://127.0.0.1:8080/metrics | head -n 30
```

The handler emits JSON access events to stdout. It normalizes route labels before
recording metrics, so arbitrary paths and request IDs cannot create unbounded
Prometheus series; every unsupported verb shares one metric label. Because the API has
no request bodies, any body framing is rejected with `Connection: close` rather than
leaving unread bytes on a reusable HTTP/1.1 connection. Delay and failure behavior
applies only to `/api/v1/work`, has a hard maximum, and is disabled unless explicitly
configured.

### Why this choice

The application is deliberately boring. Zero runtime packages make the offline path
reliable, reduce supply-chain surface, and keep a reviewer focused on operations.
Separate live and ready probes encode different controller actions: liveness answers
"should this process restart?" while readiness answers "should this instance receive
new traffic?" SIGTERM first removes readiness, rejects new work even on existing
keep-alive connections, drains accepted work, and then shuts down. This matches a
rolling deployment's expectations.

### Verification

```bash
make unit
```

The suite starts real ephemeral HTTP servers and checks configuration boundaries,
metrics, headers, request IDs, probes, injection gates, error responses, and shutdown
state. It makes no network calls outside the process.

Test a rejected unsafe setting:

```bash
OPSREADY_PORT=not-a-port PYTHONPATH=src python3 -m opsready
```

Expected: non-zero startup with a configuration error, not a partially started server.

### Failure and rollback

The service holds no user data and performs no migration. Rollback is therefore an
image/process replacement. Locally, press Ctrl-C. With the background wrapper, use
`make destroy`; it validates that the recorded PID belongs to `python -m opsready`
before sending a signal.

### Tradeoff

`http.server` is appropriate for a bounded lab workload, not an internet-facing API.
A real service should use a maintained framework/server, authentication middleware,
request body limits, TLS termination, and organization-standard telemetry libraries.
Those packages were excluded because none improves the deployment concepts being
demonstrated here.

## Step 2: make the local lifecycle reproducible

### Goal

Prove that deploy, verification, graceful shutdown, and cleanup work even when Docker
is unavailable.

### Action

`scripts/local-deploy.sh` starts the application with a PID file and JSON log under
`.runtime`, waits on readiness, and fails with recent logs if startup never succeeds.
`scripts/smoke-test.sh` verifies both probes, status, a work request, expected metric
families, request correlation, and a 404 negative path. `local-destroy.sh` handles
live, stale, and foreign PID cases.

Run the whole lifecycle:

```bash
make integration
```

Or inspect between stages:

```bash
make deploy
make verify
tail -f .runtime/opsready.log
make destroy
```

### Why this choice

Container-only repositories often make basic feedback unavailable on constrained
machines. The native path gives the application and operational contract an
independent test oracle. Readiness polling replaces arbitrary sleeps, which removes a
common source of slow and flaky automation.

### Verification

`make integration` must print a readiness confirmation, a passing smoke result, and a
graceful-stop confirmation. A second `make destroy` must also exit zero, proving
cleanup is idempotent.

```bash
make integration
make destroy
test ! -f .runtime/opsready.pid
```

### Failure and rollback

If port 8080 is occupied, select another port consistently:

```bash
make integration PORT=18080 BASE_URL=http://127.0.0.1:18080
```

If startup fails, inspect `.runtime/opsready.log`. `make clean` removes runtime caches
after stopping a known service. The cleanup script refuses to kill a PID whose command
line is unrelated; remove only a verified stale PID file manually.

### Tradeoff

This is a developer convenience deployment, not a supervisor. It does not restart a
crashed process. Compose, systemd, or Kubernetes should own long-running lifecycle.

## Step 3: produce a least-privilege OCI image

### Goal

Build the same application into a small, inspectable artifact that does not require
root or a writable root filesystem.

### Action

The [Dockerfile](../Dockerfile) has separate build and runtime stages. The build stage
creates a virtual environment and installs the project; the runtime stage copies only
that environment. It creates UID/GID 10001, switches permanently to that user, and
defines the liveness check with Python so no additional HTTP package is installed.

```bash
docker build --tag opsready:local .
docker run --rm --read-only --tmpfs /tmp \
  --cap-drop ALL --security-opt no-new-privileges \
  --publish 8080:8080 opsready:local
```

### Why this choice

The multi-stage boundary prevents build caches and packaging tools from becoming
application content. A numeric non-root identity works when no `/etc/passwd` lookup is
available. Runtime flags and Kubernetes security contexts enforce—not merely claim—
read-only and capability-free execution.

The base image uses an exact Python patch and Debian release rather than a floating
`latest` or ambiguous distribution. CI rebuilds and scans regularly; Dependabot
raises upgrade changes for review.

### Verification

```bash
docker inspect opsready:local --format '{{.Config.User}}'
docker run --rm opsready:local python -c \
  'import os; assert os.getuid() == 10001; print(os.getuid())'
```

The CI container job additionally starts the image under the hardened runtime flags,
runs the same smoke test, rejects critical known vulnerabilities, and generates an
SPDX JSON SBOM.

### Failure and rollback

If the scanner reports a base-image vulnerability, update the exact patch tag, rebuild,
rerun the application suite, and review the package diff. Do not suppress a fixed
critical issue. Roll back a broken image by selecting the last known signed digest;
never reuse its tag for different content.

### Tradeoff

An exact tag is reproducible at the version level but a registry operator can still
move a tag. Release deployments close that gap by recording and promoting a digest.
Committing a multi-architecture base digest would be stronger but requires an
automated update process that preserves all target-platform manifests.

## Step 4: assemble a complete local observability stack

### Goal

Make service behavior visible without manual dashboard/data-source configuration.

### Action

`compose.yaml` starts OpsReady, a read-only runbook server, Prometheus, Alertmanager,
and Grafana on an isolated bridge network. Configuration under `deploy/observability`
and runbooks under `docs/runbooks` are mounted read-only;
named volumes hold local time-series, alert, and dashboard state. Each service has a
health check, explicit image version, restart policy, and dropped capabilities.

```bash
make stack-up
make verify
docker compose ps
```

Grafana is available at <http://localhost:3000>. Prometheus automatically scrapes
`app:8080/metrics`, loads the rule file, and sends alerts to Alertmanager. Grafana
automatically loads the Prometheus data source and OpsReady overview dashboard.

### Why this choice

Compose is the simplest honest way to demonstrate a multi-service operational stack
locally. Provisioned configuration makes the repository, not a presenter's browser
state, the source of truth. Data volumes survive restarts for useful exploration;
configuration remains immutable.

### Verification

```bash
docker compose config --quiet
curl -fsS http://localhost:9090/-/ready
curl -fsS 'http://localhost:9090/api/v1/targets' | python3 -m json.tool
curl -fsS http://localhost:3000/api/health | python3 -m json.tool
```

Prometheus should show `app:8080` as `UP`. The dashboard should display request rate,
error ratio, p95 latency, readiness, process uptime, and build version.
Every alert's `runbook_url` should open the matching Markdown at
<http://localhost:8001>.

### Failure and rollback

Use `docker compose logs <service>` and the health status in `docker compose ps`.
Return to a clean runtime with:

```bash
make stack-down
docker compose down --volumes --remove-orphans  # also deletes local monitoring history
```

The second command is intentionally not the default because volume deletion is data
destructive.

### Tradeoff

The local Grafana credential is public and safe only on a developer machine. None of
these management ports should be internet-exposed. Production would use SSO, TLS,
durable remote storage, high availability, and a real paging receiver.

## Step 5: connect telemetry to an operational response

### Goal

Demonstrate a full symptom-to-recovery loop rather than stopping at "there is a
dashboard."

### Action

The application publishes request counts, duration histograms, inflight work,
readiness, build information, and injection state. Prometheus evaluates target-down,
not-ready, high-error, high-latency, and injection-enabled rules. Every alert links to
a matching file in `docs/runbooks`.

With Compose running:

```bash
make failure-demo
```

The bounded generator first establishes a healthy baseline, then generates slow
operations and explicit 503 responses. Injection is enabled only in local/dev
configuration and cannot be toggled remotely. See
[Observability and SLOs](OBSERVABILITY-AND-SLOS.md) for PromQL and alert timing.

### Why this choice

Alerts use user-visible symptoms—availability and latency—rather than low-level CPU
alone. That gives an on-call engineer a reason to act. Failure injection is scoped to
each synthetic request, so the exercise is deterministic and recovery is immediate.

### Verification

Open the Grafana dashboard during the demo, inspect Prometheus's Alerts page, and
confirm the service returns to healthy behavior:

```bash
make verify
curl -fsS http://localhost:8080/health/ready
```

For a quick demonstration, reduce alert `for` durations on a temporary branch. The
committed durations are intentionally less noisy and may require sustained traffic.

### Failure and rollback

If failure requests return 403, injection is correctly disabled. Use the Compose or
development overlay, never change production. Stop an accidental load generator with
Ctrl-C; it has bounded request and concurrency arguments and creates no persistent
application state.

### Tradeoff

The generated traffic is a functional incident demonstration, not a capacity test.
Real performance work needs representative payloads, an isolated environment,
resource monitoring, and statistically controlled runs.

## Step 6: express deployment policy as Kubernetes resources

### Goal

Show safe rollout and recovery behavior with native, reviewable resources.

### Action

`deploy/kubernetes/base` defines the Namespace, generated ConfigMap, ServiceAccount,
Deployment, Service, NetworkPolicy, PodDisruptionBudget, and HPA. Kustomize overlays
change the environment, autoscaling bounds, failure-injection gate, and
production scheduling policy without duplicating resources.

```bash
kubectl kustomize deploy/kubernetes/overlays/dev > /tmp/opsready-dev.yaml
kubectl kustomize deploy/kubernetes/overlays/prod > /tmp/opsready-prod.yaml
make kind-up
make resilience-test
```

The Deployment uses three distinct probes, requests/limits, a zero-unavailable
rolling strategy, topology spreading, a pre-stop drain, non-root execution, read-only
root storage, RuntimeDefault seccomp, dropped capabilities, and no API token mount.
Kustomize adds a content hash to the generated ConfigMap name and rewrites the
Deployment reference, so a reviewed configuration change creates a new pod template
instead of silently leaving old environment values in running processes.

### Why this choice

Kustomize is built into kubectl and exposes the final standard YAML. The small number
of environment differences does not justify a template language. HPA is included to
state scaling policy, while resource requests provide the CPU and memory utilization
denominators. PDB protects voluntary disruptions; it does not pretend to prevent crashes.
Deployment and overlay manifests omit `spec.replicas`, which makes the HPA the only
declarative writer instead of resetting its decisions during a configuration reapply.

### Verification

`make kind-up` fails unless rollout and smoke tests pass. Then:

```bash
kubectl -n opsready-dev get deployment,pod,service,hpa,pdb
kubectl -n opsready-dev get pod -l app.kubernetes.io/name=opsready \
  -o jsonpath='{range .items[*]}{.metadata.name}{" runAs="}{.spec.securityContext.runAsUser}{"\n"}{end}'
make resilience-test
```

Expected: at least two healthy pods in the base/CI scenario, and capacity returns
after one is deleted. Details are in [Kubernetes design](KUBERNETES.md).

### Failure and rollback

Collect `kubectl describe`, events, and current/previous logs before changing state.
Rollback a Deployment with:

```bash
kubectl -n opsready-prod rollout history deployment/opsready
kubectl -n opsready-prod rollout undo deployment/opsready
kubectl -n opsready-prod rollout status deployment/opsready --timeout=120s
```

Delete the lab cluster with `make kind-down`. The command is idempotent.

### Tradeoff

The local cluster is not a managed multi-zone control plane. The HPA can enforce its
minimum without Metrics Server, but utilization scaling needs metrics. NetworkPolicy
enforcement depends on the cluster CNI. The
resources demonstrate workload policy; they do not claim cloud-control-plane,
ingress, certificate, or secret-manager provisioning.

## Step 7: turn acceptance criteria into CI gates

### Goal

Make every important claim continuously falsifiable on pull requests.

### Action

`.github/workflows/ci.yml` separates fast quality checks, configuration policy,
container security, and a disposable Kubernetes deployment. Jobs have read-only
repository permissions unless uploading a SARIF report requires a narrow additional
permission. Concurrency cancels superseded branch runs.

The pipeline performs:

1. application tests on Python 3.11, 3.12, and 3.13;
2. repository lint plus YAML/JSON and custom security-policy validation;
3. Compose, Dockerfile, shell, Prometheus, Alertmanager, Kustomize, and schema checks;
4. a hardened container smoke test, critical vulnerability scan, and SPDX SBOM;
5. a kind rollout, smoke test, pod deletion, and capacity recovery check.

### Why this choice

Different jobs expose where a failure lives and allow safe parallel work. The same
scripts run locally and in CI, limiting "works only in the pipeline" drift. The final
kind job depends on every preceding artifact/config gate.

### Verification

```bash
make check
make integration
```

After pushing, require all CI jobs in branch protection and require branches to be up
to date before merge. See [CI/CD](CI-CD.md) for repository settings and evidence.

### Failure and rollback

CI does not mutate a shared environment. A failed run leaves no cluster after the
host is discarded. Diagnose the first failing layer locally; do not disable a check
or add a blanket scanner ignore. Revert the change if a safe fix cannot be completed
inside the delivery window.

### Tradeoff

GitHub-hosted jobs download tools and public images. Version tags plus Dependabot
provide maintainability; a regulated environment should additionally pin every
third-party action and tool image to a reviewed commit/content digest and mirror them
to an approved registry.

## Step 8: release one immutable artifact and promote its digest

### Goal

Prevent environment-specific rebuilds and make artifact provenance verifiable.

### Action

A semantic tag such as `v1.0.0` triggers `.github/workflows/release.yml`. It builds
amd64 and arm64 once, publishes to GHCR, attaches BuildKit provenance and SBOM
attestations, signs the digest keylessly with GitHub OIDC/Cosign, and stores the exact
`registry/repository@sha256:...` string as a promotion artifact.

```bash
git tag -s v1.0.0 -m 'OpsReady v1.0.0'
git push origin v1.0.0
```

Deployment tooling should consume the digest artifact, not rebuild the source and not
resolve a mutable major/minor tag.

### Why this choice

Digest promotion guarantees dev, staging, and production execute identical bytes.
Keyless signing avoids a long-lived signing key in repository secrets; the signature
identity binds the artifact to the workflow and repository. Tag-only release avoids
publishing unreviewed branch images as releases.

### Verification

After a release, retrieve `opsready-image-digest` and verify:

```bash
cosign verify \
  --certificate-identity \
    'https://github.com/OWNER/REPOSITORY/.github/workflows/release.yml@refs/tags/v1.0.0' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  "ghcr.io/OWNER/opsready@sha256:DIGEST"
```

Verify the separate GitHub provenance record as well:

```bash
gh attestation verify \
  'oci://ghcr.io/OWNER/REPOSITORY@sha256:DIGEST' \
  --repo OWNER/REPOSITORY
```

Then set that digest on a non-production Deployment and run the smoke suite before
approval to production.

### Failure and rollback

Do not move or overwrite a release tag. If publishing or signing fails, fix the
workflow and create a new patch version. Production rollback selects the previously
approved digest, waits for rollout, and reruns smoke tests. The
[rollback runbook](runbooks/rollback.md) gives exact commands.

### Tradeoff

This repository cannot prescribe a company's approval system or target cluster.
Accordingly, release stops at a signed promotion artifact. An organization should add
protected GitHub environments, workload-identity deployment credentials, policy
admission, and progressive traffic shifting around this artifact contract.

## Completion checklist

- [ ] `make bootstrap` identifies all core prerequisites.
- [ ] `make check` passes from a clean clone.
- [ ] `make integration` deploys, verifies, and cleans up.
- [ ] `make stack-up && make failure-demo` produces visible telemetry.
- [ ] Every Prometheus alert links to a usable runbook.
- [ ] Both Kustomize overlays render and pass schema/policy validation.
- [ ] `make kind-up && make resilience-test` proves rollout and recovery.
- [ ] CI is required by branch protection.
- [ ] A release records one signed digest and its SBOM/provenance.
- [ ] Production-specific residual risks in [Security](SECURITY.md) have owners.
