# Runbook: OpsReady high error rate

## Alert meaning and impact

`OpsReadyHighErrorRate` fires when more than 5% of `/api/v1/work` requests from an
instance are HTTP 5xx responses for one minute, provided the instance is receiving more
than 0.1 work requests per second. The alert uses a two-minute rate window.

The impact ranges from one deliberately failed lab request path to broad user-visible
failure. OpsReady can intentionally return HTTP 503 for
`/api/v1/work?fail=true` when failure injection is enabled, so first determine whether
the traffic is authorized exercise traffic. Do not dismiss the alert merely because the
feature is available.

The Prometheus commands apply to the local Compose observability stack. Kubernetes
commands use namespace `opsready-dev`.

## Immediate triage

Measure the ratio, identify affected routes/statuses, and capture the active version:

```bash
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=(sum by (instance) (rate(opsready_http_requests_total{job="opsready",status=~"5.."}[2m])) / clamp_min(sum by (instance) (rate(opsready_http_requests_total{job="opsready"}[2m])), 0.001))' \
  | python3 -m json.tool
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=sum by (instance,route,status) (rate(opsready_http_requests_total{job="opsready"}[2m]))' \
  | python3 -m json.tool
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=opsready_build_info{job="opsready"}' \
  | python3 -m json.tool
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=opsready_failure_injection_enabled{job="opsready"}' \
  | python3 -m json.tool
docker compose ps app
docker compose logs --since=15m --timestamps app
```

For Kubernetes, capture rollout, configuration, and error logs:

```bash
kubectl -n opsready-dev get deployment/opsready -o wide
kubectl -n opsready-dev get pods \
  -l app.kubernetes.io/name=opsready -o wide
configmap="$(kubectl -n opsready-dev get deployment/opsready \
  -o jsonpath='{.spec.template.spec.containers[0].envFrom[0].configMapRef.name}')"
kubectl -n opsready-dev get "configmap/$configmap" \
  -o jsonpath='{.data.OPSREADY_ENVIRONMENT}{" failure_injection="}{.data.OPSREADY_ENABLE_FAILURE_INJECTION}{" max_delay_ms="}{.data.OPSREADY_MAX_DELAY_MS}{"\n"}'
kubectl -n opsready-dev rollout history deployment/opsready
kubectl -n opsready-dev logs \
  -l app.kubernetes.io/name=opsready \
  --all-containers=true --prefix --since=15m \
  | grep -E '"status":5[0-9][0-9]|exception_type|configuration_error' || true
kubectl -n opsready-dev get events --sort-by=.lastTimestamp
```

Ask whether `make failure-demo`, `scripts/incident-demo.sh`, or another load generator is
running. Record the answer and incident start time.

## Diagnosis branches

### Errors are intentional failure-injection requests

The route query shows status `503` concentrated on `/api/v1/work`, logs contain
`injected_failure`, and failure injection is `1` or configured `true`.

```bash
docker compose logs --since=15m app \
  | grep -E 'injected_failure|"route":"/api/v1/work"'
kubectl -n opsready-dev logs \
  -l app.kubernetes.io/name=opsready \
  --all-containers=true --prefix --since=15m \
  | grep -E 'injected_failure|"route":"/api/v1/work"' || true
```

If the exercise is authorized, stop its traffic and monitor recovery. If it is not
authorized, treat it as misuse and disable the capability using the failure-injection
runbook.

### Errors began with a new image or configuration

Compare image, ReplicaSets, and rollout time with the alert start:

```bash
kubectl -n opsready-dev get deployment/opsready \
  -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'
kubectl -n opsready-dev get replicasets \
  -l app.kubernetes.io/name=opsready \
  -o custom-columns='NAME:.metadata.name,DESIRED:.spec.replicas,READY:.status.readyReplicas,CREATED:.metadata.creationTimestamp,IMAGE:.spec.template.spec.containers[0].image'
kubectl -n opsready-dev describe deployment/opsready
```

A sharp error increase isolated to the new revision is a rollback candidate. Preserve
logs from a failing pod before rollback.

### Errors are exceptions rather than injected responses

OpsReady logs `exception_type` at its defensive error boundary. Group recent failures:

```bash
docker compose logs --since=30m app \
  | grep -E 'exception_type|"status":503'
kubectl -n opsready-dev logs \
  -l app.kubernetes.io/name=opsready \
  --all-containers=true --prefix --since=30m \
  | grep -E 'exception_type|"status":503' || true
```

Capture a request ID from a failure and find its complete log entry. Repeated exception
types on ordinary requests indicate an application defect, not load shedding.

### The alert is isolated to one instance

Compare the per-instance PromQL results. In Kubernetes, map errors to pod-prefixed logs
and compare restarts and node placement:

```bash
kubectl -n opsready-dev get pods \
  -l app.kubernetes.io/name=opsready \
  -o custom-columns='NAME:.metadata.name,NODE:.spec.nodeName,READY:.status.containerStatuses[0].ready,RESTARTS:.status.containerStatuses[0].restartCount'
```

One bad replica suggests corrupted runtime state or a node-specific problem. All
instances failing together suggests bad traffic, configuration, or a release defect.

## Mitigation

Stop the process generating intentional failures. For an unauthorized Kubernetes dev
deployment, immediately disable the feature in the live ConfigMap and restart pods:

```bash
configmap="$(kubectl -n opsready-dev get deployment/opsready \
  -o jsonpath='{.spec.template.spec.containers[0].envFrom[0].configMapRef.name}')"
kubectl -n opsready-dev patch "configmap/$configmap" --type merge \
  -p '{"data":{"OPSREADY_ENABLE_FAILURE_INJECTION":"false","OPSREADY_MAX_DELAY_MS":"0"}}'
kubectl -n opsready-dev rollout restart deployment/opsready
kubectl -n opsready-dev rollout status deployment/opsready --timeout=120s
```

That patch is emergency state and will be overwritten by the next Kustomize apply.
Make the same change in the appropriate overlay before closing the incident.

For Compose, set `OPSREADY_ENABLE_FAILURE_INJECTION` to `false` and
`OPSREADY_MAX_DELAY_MS` to `0` in `compose.yaml`, validate, and recreate the app:

```bash
docker compose config --quiet
docker compose up --detach --no-deps --build --force-recreate app
```

For a release regression, follow [rollback.md](rollback.md). For one anomalous pod when
other replicas are healthy, replace only that pod:

```bash
pod='<affected-pod-name>'
kubectl -n opsready-dev delete pod "$pod"
kubectl -n opsready-dev rollout status deployment/opsready --timeout=120s
```

Do not suppress the alert or return false success responses as mitigation.

## Verification

Run a healthy request and the smoke suite:

```bash
curl --fail --silent --show-error \
  'http://127.0.0.1:8080/api/v1/work?delay_ms=0'
BASE_URL='http://127.0.0.1:8080' ./scripts/smoke-test.sh
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=(sum(rate(opsready_http_requests_total{job="opsready",status=~"5.."}[2m])) / clamp_min(sum(rate(opsready_http_requests_total{job="opsready"}[2m])), 0.001))' \
  | python3 -m json.tool
```

For Kubernetes, port-forward and exercise the normal path:

```bash
kubectl -n opsready-dev port-forward service/opsready 18080:8080
```

In another terminal:

```bash
curl --fail --silent --show-error \
  'http://127.0.0.1:18080/api/v1/work?delay_ms=0'
BASE_URL='http://127.0.0.1:18080' ./scripts/smoke-test.sh
kubectl -n opsready-dev get deployment/opsready
```

The current error ratio must be below 5%, ordinary requests must succeed, and the alert
must resolve after the rate window and `for` duration clear.

## Escalation

Escalate immediately when failures affect ordinary traffic, exceed 25%, affect every
replica, or begin after a release with no known-good rollback. Include route/status
rates, affected request IDs, exception types, image and revision, configuration, and
mitigation results.

Escalate unauthorized use of failure injection to the project owner. Escalate a
node-specific pattern to the platform owner with pod-to-node mapping and events.

## Follow-up

- Document whether the traffic was intentional and who authorized it.
- Add a regression test for any application exception.
- Keep failure injection disabled in production overlays and release artifacts.
- Review alert thresholds against observed user impact and traffic volume.
- Link the incident to the responsible code, configuration, or traffic change.
