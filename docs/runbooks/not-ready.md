# Runbook: OpsReady alive but not ready

## Alert meaning and impact

`OpsReadyNotReady` fires when `opsready_ready{job="opsready"} == 0` for five
minutes. The process is alive, but it has withdrawn itself from service. OpsReady sets
this gauge to zero while performing graceful shutdown and draining active work.

A short transition during a rollout is expected. Five continuous minutes is not. With
all local development replicas, all requests can be unavailable; with multiple replicas,
capacity and redundancy are reduced.

The Compose stack supplies the local Prometheus alert. Kubernetes triage uses the
`opsready-dev` namespace.

## Immediate triage

Confirm readiness, in-progress work, and whether a shutdown or rollout is active:

```bash
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=opsready_ready{job="opsready"}' | python3 -m json.tool
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=opsready_http_requests_in_progress{job="opsready"}' \
  | python3 -m json.tool
curl --silent --show-error --max-time 3 \
  -o /dev/null -w 'live=%{http_code}\n' \
  'http://127.0.0.1:8080/health/live'
curl --silent --show-error --max-time 3 \
  -o /dev/null -w 'ready=%{http_code}\n' \
  'http://127.0.0.1:8080/health/ready'
docker compose ps app
docker compose logs --since=15m --timestamps app
```

For Kubernetes:

```bash
kubectl -n opsready-dev get deployment/opsready
kubectl -n opsready-dev get pods \
  -l app.kubernetes.io/name=opsready \
  -o custom-columns='NAME:.metadata.name,PHASE:.status.phase,READY:.status.containerStatuses[0].ready,RESTARTS:.status.containerStatuses[0].restartCount,DELETING:.metadata.deletionTimestamp'
kubectl -n opsready-dev rollout status deployment/opsready --timeout=10s
kubectl -n opsready-dev get events --sort-by=.lastTimestamp
kubectl -n opsready-dev logs \
  -l app.kubernetes.io/name=opsready \
  --all-containers=true --prefix --since=15m
```

## Diagnosis branches

### A shutdown is draining active work

Look for a termination timestamp, a rollout in progress, and a non-zero in-progress
gauge. A deliberately slow request can hold the process until
`OPSREADY_SHUTDOWN_TIMEOUT_SECONDS` expires.

```bash
kubectl -n opsready-dev get pods \
  -l app.kubernetes.io/name=opsready \
  -o jsonpath='{range .items[*]}{.metadata.name}{" terminating="}{.metadata.deletionTimestamp}{" ready="}{.status.containerStatuses[0].ready}{"\n"}{end}'
kubectl -n opsready-dev get deployment/opsready \
  -o jsonpath='{.status.updatedReplicas}{" updated, "}{.status.readyReplicas}{" ready, "}{.status.unavailableReplicas}{" unavailable\n"}'
```

If another ready replica is serving traffic and the terminating pod disappears within
the configured grace period, no intervention is required.

### The container is healthy but readiness remains 503

Query the pod directly to distinguish Service routing from application state. Run the
port-forward in one terminal:

```bash
pod="$(kubectl -n opsready-dev get pods \
  -l app.kubernetes.io/name=opsready \
  -o jsonpath='{.items[0].metadata.name}')"
kubectl -n opsready-dev port-forward "pod/$pod" 18080:8080
```

In another terminal:

```bash
curl --silent --show-error --include 'http://127.0.0.1:18080/health/live'
curl --silent --show-error --include 'http://127.0.0.1:18080/health/ready'
curl --fail --silent --show-error 'http://127.0.0.1:18080/metrics' \
  | grep -E '^opsready_(ready|http_requests_in_progress) '
```

Liveness `200` plus readiness `503` confirms an application drain state. Liveness
failure belongs in [service-down.md](service-down.md).

### A rollout cannot establish minimum readiness

Inspect the new ReplicaSet and probe failures:

```bash
kubectl -n opsready-dev get replicasets \
  -l app.kubernetes.io/name=opsready -o wide
kubectl -n opsready-dev describe deployment/opsready
kubectl -n opsready-dev describe pod \
  -l app.kubernetes.io/name=opsready
kubectl -n opsready-dev rollout history deployment/opsready
```

Common causes are a bad image, invalid configuration, too-tight resource limits, or a
probe path/port mismatch. If the current revision introduced the symptom, roll it back.

### Compose is stuck in a drain state

Check whether the process received a stop signal while a long request was active:

```bash
docker compose logs --since=30m --timestamps app \
  | grep -E 'shutdown|http_request|server_'
docker inspect "$(docker compose ps --quiet app)" \
  --format '{{json .State.Health}}' | python3 -m json.tool
```

If no intentional restart occurred, preserve logs and treat this as an application
defect.

## Mitigation

First stop any local load or incident generator. Then allow one full shutdown timeout
for existing work to drain. Do not kill a terminating pod while it is safely draining
unless the entire service is unavailable.

If a Compose process remains stuck after the drain deadline:

```bash
docker compose restart app
docker compose ps app
```

If one Kubernetes pod is stuck but other replicas are ready, delete only the affected
pod and let the Deployment replace it:

```bash
pod='<affected-pod-name>'
kubectl -n opsready-dev delete pod "$pod" --grace-period=30
kubectl -n opsready-dev rollout status deployment/opsready --timeout=120s
```

If all new pods became not-ready during a release, follow [rollback.md](rollback.md).
Do not work around a bad release by weakening readiness probes.

## Verification

For Compose:

```bash
curl --fail --silent --show-error 'http://127.0.0.1:8080/health/ready'
BASE_URL='http://127.0.0.1:8080' ./scripts/smoke-test.sh
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=opsready_ready{job="opsready"}' | python3 -m json.tool
```

For Kubernetes:

```bash
kubectl -n opsready-dev wait \
  --for=condition=available deployment/opsready --timeout=120s
kubectl -n opsready-dev get pods \
  -l app.kubernetes.io/name=opsready
kubectl -n opsready-dev get endpointslice \
  -l kubernetes.io/service-name=opsready -o wide
```

All desired replicas must be ready, the Service must have ready endpoints, the smoke
test must pass, and `opsready_ready` must return to `1`.

## Escalation

Escalate to the service owner if readiness stays false beyond the shutdown timeout, if
all replicas are not-ready, or if the condition recurs without a deployment. Provide
probe output, in-progress request count, logs surrounding the shutdown signal, pod
conditions, events, image, and rollout revision.

Escalate to the platform owner if healthy pods are incorrectly removed from Service
endpoints or kubelet probe behavior differs across nodes.

## Follow-up

- Determine who or what initiated shutdown.
- Compare actual drain duration with the configured ten-second application timeout and
  the Kubernetes 30-second termination grace period.
- Add a test for any request pattern that prevented clean drain.
- Review replica count and PodDisruptionBudget if the transition caused user impact.
- Update rollout automation if it did not wait for readiness.
