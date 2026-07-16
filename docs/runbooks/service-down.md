# Runbook: OpsReady target down

## Alert meaning and impact

`OpsReadyTargetDown` fires when `up{job="opsready"} == 0` for two minutes. Prometheus
cannot complete a scrape of the application. This can mean the process is down, the
container or pod is unreachable, or the metrics path is failing.

Treat the alert as a critical availability incident. User requests may also be failing,
but a scrape-only network or configuration fault can produce the same alert. Confirm the
user path before restarting anything.

The local observability stack monitors the Compose service. Kubernetes commands below
apply when the workload is deployed through `deploy/kubernetes/overlays/dev`; its
namespace is always `opsready-dev`.

## Immediate triage

Capture current state before making a change:

```bash
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=up{job="opsready"}' | python3 -m json.tool
curl --silent --show-error --max-time 3 \
  -o /dev/null -w 'live_http_status=%{http_code}\n' \
  'http://127.0.0.1:8080/health/live'
docker compose ps
docker compose logs --since=15m --timestamps app
```

For Kubernetes, collect workload, endpoint, rollout, and event state:

```bash
kubectl -n opsready-dev get deployment/opsready
kubectl -n opsready-dev get pods \
  -l app.kubernetes.io/name=opsready -o wide
kubectl -n opsready-dev get endpointslice \
  -l kubernetes.io/service-name=opsready -o wide
kubectl -n opsready-dev rollout status deployment/opsready --timeout=10s
kubectl -n opsready-dev get events --sort-by=.lastTimestamp
kubectl -n opsready-dev logs \
  -l app.kubernetes.io/name=opsready \
  --all-containers=true --prefix --since=15m
```

If this followed a deployment, record the image and revision before proceeding:

```bash
kubectl -n opsready-dev get deployment/opsready \
  -o jsonpath='{.metadata.generation}{" generation; image="}{.spec.template.spec.containers[0].image}{"\n"}'
kubectl -n opsready-dev rollout history deployment/opsready
```

## Diagnosis branches

### Compose app is exited or repeatedly restarting

Inspect its terminal state and recent logs:

```bash
container_id="$(docker compose ps --all --quiet app)"
docker inspect "$container_id" --format '{{json .State}}' | python3 -m json.tool
docker compose logs --since=30m --timestamps app
```

- Exit code `2` with a `configuration_error` event indicates an invalid environment
  value. Correct the value in `compose.yaml` or `.env`.
- Exit code `137`, `OOMKilled`, or an out-of-memory message indicates resource pressure.
- A bind error usually means another process owns port 8080; run
  `ss -ltnp 'sport = :8080'` on Linux.
- A Python traceback or repeated `server_failed` event is an application failure. If it
  began with a new image, use the rollback runbook.

### App health succeeds but Prometheus still reports down

This is a scrape-path incident, not an application outage. Compare the application
metric endpoint with Prometheus target discovery:

```bash
curl --fail --silent --show-error 'http://127.0.0.1:8080/metrics' | head -n 20
curl --fail --silent --show-error \
  'http://127.0.0.1:9090/api/v1/targets?state=active' | python3 -m json.tool
docker compose exec prometheus \
  promtool check config /etc/prometheus/prometheus.yml
docker compose logs --since=15m --timestamps prometheus
```

Look for a wrong target (`app:8080` is expected), DNS errors, timeout errors, or an
invalid Prometheus configuration.

### Kubernetes has no running pods

Describe a failed or pending pod and inspect scheduling, image, and security events:

```bash
kubectl -n opsready-dev describe deployment/opsready
kubectl -n opsready-dev describe pod \
  -l app.kubernetes.io/name=opsready
kubectl -n opsready-dev get replicasets \
  -l app.kubernetes.io/name=opsready -o wide
```

- `ImagePullBackOff` means the image is unavailable to the node. For the local kind
  workflow, rebuild and load it with `make kind-up`.
- `CrashLoopBackOff` plus `configuration_error` means the ConfigMap contains an invalid
  value.
- `FailedScheduling` points to unavailable resources, node readiness, or a scheduling
  constraint.
- Probe failures with a running process require the not-ready runbook.

### Kubernetes pods run but the Service has no ready endpoints

Compare pod readiness with the Service selector:

```bash
kubectl -n opsready-dev get service/opsready -o yaml
kubectl -n opsready-dev get pods --show-labels \
  -l app.kubernetes.io/name=opsready
kubectl -n opsready-dev get endpointslice \
  -l kubernetes.io/service-name=opsready -o yaml
```

The Service selector must match `app.kubernetes.io/name=opsready` and
`app.kubernetes.io/component=api`. If labels match but endpoint readiness is false,
follow the not-ready runbook.

## Mitigation

For a transient Compose process failure, recreate only the application after preserving
the logs:

```bash
docker compose up --detach --no-deps --build --force-recreate app
docker compose ps app
```

For a transient Kubernetes process failure with a known-good image:

```bash
kubectl -n opsready-dev rollout restart deployment/opsready
kubectl -n opsready-dev rollout status deployment/opsready --timeout=120s
```

If the incident began immediately after a release, do not repeatedly restart the bad
version. Follow [rollback.md](rollback.md). If configuration is wrong, correct the
Kustomize source, render it, and apply it:

```bash
kubectl kustomize deploy/kubernetes/overlays/dev > /tmp/opsready-dev.yaml
kubectl apply -k deploy/kubernetes/overlays/dev
kubectl -n opsready-dev rollout status deployment/opsready --timeout=120s
```

## Verification

Verify both user traffic and monitoring recovery:

```bash
curl --fail --silent --show-error 'http://127.0.0.1:8080/health/live'
curl --fail --silent --show-error 'http://127.0.0.1:8080/health/ready'
BASE_URL='http://127.0.0.1:8080' ./scripts/smoke-test.sh
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=up{job="opsready"}' | python3 -m json.tool
```

For Kubernetes, use a temporary port-forward in one terminal:

```bash
kubectl -n opsready-dev port-forward service/opsready 18080:8080
```

Then verify from another terminal:

```bash
BASE_URL='http://127.0.0.1:18080' ./scripts/smoke-test.sh
kubectl -n opsready-dev get deployment/opsready
kubectl -n opsready-dev get endpointslice \
  -l kubernetes.io/service-name=opsready
```

Prometheus must show `up=1`, the smoke test must pass, and the alert must resolve after
the next evaluation interval.

## Escalation

Escalate to the service owner immediately if all replicas are unavailable, rollback is
not possible, or the service remains unavailable for ten minutes. Include:

- incident start time and affected deployment target;
- Prometheus query output and current alert state;
- image name, rollout history, and the last 15 minutes of logs;
- pod/container exit reasons and relevant events;
- every mitigation attempted and its result.

Escalate to the platform owner when nodes are `NotReady`, scheduling fails across
unrelated workloads, kind/Docker networking is broken, or registry access prevents a
known-good image from starting.

## Follow-up

- Write an incident timeline with detection, mitigation, and recovery times.
- Fix the configuration, code, image publication, or scrape rule that caused the event.
- Add a regression test that reproduces the failure mode.
- Confirm the alert duration and severity matched user impact.
- Update this runbook if any command or decision point was unclear during response.
