# Runbook: OpsReady high latency

## Alert meaning and impact

`OpsReadyHighLatency` fires when the two-minute p95 successful `/api/v1/work` duration
for an instance stays above 250 milliseconds for one minute. At least 5% of successful
requests are taking longer than the alert threshold. Timeouts, queue growth, and reduced
capacity can follow even while health checks remain green.

OpsReady deliberately supports bounded delay through `/api/v1/work?delay_ms=N`. The
Compose deployment allows up to 5000 ms and the development Kubernetes overlay allows
up to 1500 ms. Establish whether slow requests are an authorized exercise before
changing capacity or restarting healthy processes.

Prometheus commands apply to the Compose stack. Kubernetes commands use namespace
`opsready-dev`.

## Immediate triage

Measure overall and per-route p95, request rate, and concurrency:

```bash
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=histogram_quantile(0.95, sum by (le,instance) (rate(opsready_http_request_duration_seconds_bucket{job="opsready",outcome="success"}[2m])))' \
  | python3 -m json.tool
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=histogram_quantile(0.95, sum by (le,instance,route) (rate(opsready_http_request_duration_seconds_bucket{job="opsready",outcome="success"}[2m])))' \
  | python3 -m json.tool
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=sum by (instance,route) (rate(opsready_http_requests_total{job="opsready"}[2m]))' \
  | python3 -m json.tool
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=opsready_http_requests_in_progress{job="opsready"}' \
  | python3 -m json.tool
docker stats --no-stream "$(docker compose ps --quiet app)"
docker compose logs --since=15m --timestamps app
```

For Kubernetes:

```bash
kubectl -n opsready-dev get deployment/opsready
kubectl -n opsready-dev get pods \
  -l app.kubernetes.io/name=opsready -o wide
kubectl -n opsready-dev get hpa/opsready
kubectl -n opsready-dev top pods \
  -l app.kubernetes.io/name=opsready || true
configmap="$(kubectl -n opsready-dev get deployment/opsready \
  -o jsonpath='{.spec.template.spec.containers[0].envFrom[0].configMapRef.name}')"
kubectl -n opsready-dev get "configmap/$configmap" \
  -o jsonpath='{.data.OPSREADY_MAX_DELAY_MS}{" max delay ms; failure injection="}{.data.OPSREADY_ENABLE_FAILURE_INJECTION}{"\n"}'
kubectl -n opsready-dev logs \
  -l app.kubernetes.io/name=opsready \
  --all-containers=true --prefix --since=15m
kubectl -n opsready-dev get events --sort-by=.lastTimestamp
```

`kubectl top` requires Metrics Server. Its failure does not itself indicate an OpsReady
failure; continue with pod state, logs, and Prometheus data.

## Diagnosis branches

### Latency is concentrated on the work route

If per-route p95 is high only for `/api/v1/work`, inspect request logs for intentional
delays:

```bash
docker compose logs --since=15m app \
  | grep -E '"route":"/api/v1/work"|"duration_ms"'
kubectl -n opsready-dev logs \
  -l app.kubernetes.io/name=opsready \
  --all-containers=true --prefix --since=15m \
  | grep -E '"route":"/api/v1/work"|"duration_ms"' || true
```

Confirm whether `make failure-demo`, `scripts/incident-demo.sh`, or a custom load test
is running. Authorized exercise traffic should be stopped and allowed to age out of the
two-minute window.

### Concurrency and resource use are high

A rising `opsready_http_requests_in_progress` gauge with high CPU or memory indicates
capacity pressure or excessive concurrency. Inspect HPA conditions and pod throttling or
OOM events:

```bash
kubectl -n opsready-dev describe hpa/opsready
kubectl -n opsready-dev describe pods \
  -l app.kubernetes.io/name=opsready
kubectl -n opsready-dev get pods \
  -l app.kubernetes.io/name=opsready \
  -o custom-columns='NAME:.metadata.name,RESTARTS:.status.containerStatuses[0].restartCount,LAST_REASON:.status.containerStatuses[0].lastState.terminated.reason,NODE:.spec.nodeName'
```

If traffic is legitimate and all pods show the same saturation, add temporary capacity.
If one pod or node differs, replace or investigate only that instance.

### Latency began with a rollout

Compare current image, ReplicaSet age, and alert start:

```bash
kubectl -n opsready-dev rollout history deployment/opsready
kubectl -n opsready-dev get replicasets \
  -l app.kubernetes.io/name=opsready \
  -o custom-columns='NAME:.metadata.name,READY:.status.readyReplicas,CREATED:.metadata.creationTimestamp,IMAGE:.spec.template.spec.containers[0].image'
kubectl -n opsready-dev get deployment/opsready \
  -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'
```

A new revision that is slow under the same request rate is a rollback candidate.

### Application latency is normal but clients are slow

The application histogram measures server handling time. If it is below threshold while
external clients report latency, investigate port-forwarding, Docker networking, the
host, or the client path. Compare a direct local request:

```bash
curl --silent --show-error --output /dev/null \
  --write-out 'connect=%{time_connect} starttransfer=%{time_starttransfer} total=%{time_total}\n' \
  'http://127.0.0.1:8080/api/v1/work?delay_ms=0'
docker compose exec prometheus wget -q -O /dev/null \
  'http://app:8080/api/v1/work?delay_ms=0'
```

Fast in-network access plus a slow host request points outside the application.

## Mitigation

Stop intentional slow traffic first. If delay injection is unauthorized in Kubernetes,
set the live cap to zero and restart the workload:

```bash
configmap="$(kubectl -n opsready-dev get deployment/opsready \
  -o jsonpath='{.spec.template.spec.containers[0].envFrom[0].configMapRef.name}')"
kubectl -n opsready-dev patch "configmap/$configmap" --type merge \
  -p '{"data":{"OPSREADY_MAX_DELAY_MS":"0"}}'
kubectl -n opsready-dev rollout restart deployment/opsready
kubectl -n opsready-dev rollout status deployment/opsready --timeout=120s
```

Persist the same change in the overlay; the patch alone is configuration drift. For
Compose, change `OPSREADY_MAX_DELAY_MS` to `0`, then run:

```bash
docker compose config --quiet
docker compose up --detach --no-deps --build --force-recreate app
```

If legitimate load exceeds current capacity and nodes have room, temporarily scale the
development deployment:

```bash
kubectl -n opsready-dev scale deployment/opsready --replicas=3
kubectl -n opsready-dev rollout status deployment/opsready --timeout=120s
kubectl -n opsready-dev get hpa/opsready
```

The HPA remains authoritative and may later change this replica count. If the symptom
began with a release, use [rollback.md](rollback.md). Do not restart every healthy pod at
once; that reduces capacity during the incident.

## Verification

Exercise the ordinary path and watch p95 recover:

```bash
python3 scripts/load-test.py \
  --url 'http://127.0.0.1:8080' \
  --path '/api/v1/work?delay_ms=0' \
  --requests 100 --concurrency 10
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=histogram_quantile(0.95, sum by (le,instance) (rate(opsready_http_request_duration_seconds_bucket{job="opsready",outcome="success"}[2m])))' \
  | python3 -m json.tool
```

For Kubernetes, port-forward in one terminal:

```bash
kubectl -n opsready-dev port-forward service/opsready 18080:8080
```

Then run from another terminal:

```bash
python3 scripts/load-test.py \
  --url 'http://127.0.0.1:18080' \
  --path '/api/v1/work?delay_ms=0' \
  --requests 100 --concurrency 10
kubectl -n opsready-dev get deployment/opsready
```

Healthy requests must pass, p95 must fall below 250 ms, concurrency must return to its
baseline, and the alert must resolve after its evaluation window clears.

## Escalation

Escalate to the service owner when p95 exceeds two seconds, ordinary health/status
routes are slow, latency continues after load stops, or a regression has no safe
rollback. Include per-route p95, request rate, concurrency, resource observations,
image/revision, and representative request IDs.

Escalate to the platform owner when multiple workloads on a node are slow, pods cannot
schedule needed capacity, or the application histogram is healthy while the cluster
network path is slow.

## Follow-up

- Record whether delay traffic, saturation, a code regression, or infrastructure caused
  the incident.
- Add a representative load or regression test.
- Reassess requests, limits, HPA thresholds, and replica minimums using captured data.
- Keep production delay caps at zero.
- Compare the alert threshold with the documented latency SLO and observed user impact.
