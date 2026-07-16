# Runbook: Failure injection enabled

## Alert meaning and impact

`OpsReadyFailureInjectionEnabled` fires when
`opsready_failure_injection_enabled{job="opsready"} == 1` for one minute. An enabled
instance accepts `fail=true` on `/api/v1/work` and can intentionally return HTTP 503.
Bounded latency injection is controlled separately by `OPSREADY_MAX_DELAY_MS`.

The setting is intentional in the local Compose configuration and the Kubernetes
development overlay. In those environments, this warning is a safety reminder during a
lab exercise. It is a security and availability incident if the target identifies itself
as production or if enablement was not authorized.

Prometheus commands apply to the Compose observability stack. Kubernetes commands use
the `opsready-dev` namespace.

## Immediate triage

Identify the environment, active setting, image, and whether injected failures are
occurring:

```bash
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=opsready_failure_injection_enabled{job="opsready"}' \
  | python3 -m json.tool
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=opsready_build_info{job="opsready"}' \
  | python3 -m json.tool
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=sum by (route,status) (rate(opsready_http_requests_total{job="opsready"}[5m]))' \
  | python3 -m json.tool
docker inspect "$(docker compose ps --quiet app)" \
  --format '{{range .Config.Env}}{{println .}}{{end}}' \
  | grep -E '^OPSREADY_(ENVIRONMENT|ENABLE_FAILURE_INJECTION|MAX_DELAY_MS)='
docker compose logs --since=15m --timestamps app \
  | grep -E 'injected_failure|"status":503' || true
```

For Kubernetes:

```bash
configmap="$(kubectl -n opsready-dev get deployment/opsready \
  -o jsonpath='{.spec.template.spec.containers[0].envFrom[0].configMapRef.name}')"
kubectl -n opsready-dev get "configmap/$configmap" \
  -o jsonpath='{.data.OPSREADY_ENVIRONMENT}{" failure_injection="}{.data.OPSREADY_ENABLE_FAILURE_INJECTION}{" max_delay_ms="}{.data.OPSREADY_MAX_DELAY_MS}{"\n"}'
kubectl -n opsready-dev get deployment/opsready \
  -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'
kubectl -n opsready-dev get pods \
  -l app.kubernetes.io/name=opsready -o wide
kubectl -n opsready-dev logs \
  -l app.kubernetes.io/name=opsready \
  --all-containers=true --prefix --since=15m \
  | grep -E 'injected_failure|"status":503' || true
kubectl -n opsready-dev get events --sort-by=.lastTimestamp
```

Ask who enabled the setting, for which exercise, and when it should be disabled. Record
the answer before changing an authorized development exercise.

## Diagnosis branches

### Expected local or development configuration

Compose sets `OPSREADY_ENVIRONMENT=local` and enables failure injection. The development
Kustomize overlay sets environment `dev` and also enables it. If the exercise is active,
the alert is expected; confirm the stack is bound to loopback and not remotely exposed:

```bash
docker compose ps
ss -ltn 'sport = :8080 or sport = :9090 or sport = :9093 or sport = :3000'
kubectl -n opsready-dev get service/opsready -o wide
```

Compose ports should be published on `127.0.0.1`. The Kubernetes Service should remain
`ClusterIP`; access it through an intentional port-forward.

### Environment claims to be production

An `environment="prod"` build-info label or production configuration with the gauge at
`1` is a release-policy violation. Confirm that the production overlay renders safe
values:

```bash
kubectl kustomize deploy/kubernetes/overlays/prod \
  | grep -E 'OPSREADY_(ENVIRONMENT|ENABLE_FAILURE_INJECTION|MAX_DELAY_MS)' -A 1
```

The expected values are `prod`, `false`, and `0`. If rendered configuration is safe but
the running metric is not, configuration drift or the wrong overlay was deployed.

### Setting is enabled and failures are actively being requested

The route/status PromQL query shows HTTP 503 on `/api/v1/work`, and logs contain
`injected_failure`. Determine whether `scripts/incident-demo.sh`, `make failure-demo`, or
another client is still running. Unauthorized requests should be stopped and handled as
an incident even if the environment is development.

### Alert remains after configuration was changed

Environment-backed configuration is read at process startup. Changing a ConfigMap or
Compose model does not update a running process. Compare desired and running values, then
confirm a rollout occurred:

```bash
kubectl -n opsready-dev rollout history deployment/opsready
kubectl -n opsready-dev get pods \
  -l app.kubernetes.io/name=opsready \
  -o custom-columns='NAME:.metadata.name,CREATED:.metadata.creationTimestamp,IMAGE:.spec.containers[0].image'
docker compose ps app
```

If the desired value is false but the metric is one, recreate the process.

## Mitigation

For unexpected Kubernetes enablement, disable both failure and delay injection, then
restart the Deployment so it reads the corrected environment:

```bash
configmap="$(kubectl -n opsready-dev get deployment/opsready \
  -o jsonpath='{.spec.template.spec.containers[0].envFrom[0].configMapRef.name}')"
kubectl -n opsready-dev patch "configmap/$configmap" --type merge \
  -p '{"data":{"OPSREADY_ENABLE_FAILURE_INJECTION":"false","OPSREADY_MAX_DELAY_MS":"0"}}'
kubectl -n opsready-dev rollout restart deployment/opsready
kubectl -n opsready-dev rollout status deployment/opsready --timeout=120s
```

This is an emergency live patch. Make the same change in the source overlay or a later
`kubectl apply -k` will re-enable the feature.

For Compose, change `OPSREADY_ENABLE_FAILURE_INJECTION` to `false` and
`OPSREADY_MAX_DELAY_MS` to `0` in `compose.yaml`, then validate and recreate the app:

```bash
docker compose config --quiet
docker compose up --detach --no-deps --build --force-recreate app
docker compose ps app
```

Stop unauthorized traffic at its source. If enablement arrived with an untrusted or
incorrect image, follow [rollback.md](rollback.md) instead of only patching runtime
configuration.

## Verification

For Compose, confirm the gauge is zero and an intentional failure is rejected with HTTP
403:

```bash
curl --fail --silent --show-error 'http://127.0.0.1:8080/metrics' \
  | grep '^opsready_failure_injection_enabled 0$'
status="$(curl --silent --show-error --output /tmp/opsready-failure-check.json \
  --write-out '%{http_code}' \
  'http://127.0.0.1:8080/api/v1/work?fail=true')"
test "$status" = '403'
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=opsready_failure_injection_enabled{job="opsready"}' \
  | python3 -m json.tool
```

For Kubernetes, port-forward in one terminal:

```bash
kubectl -n opsready-dev port-forward service/opsready 18080:8080
```

Then verify in another terminal:

```bash
curl --fail --silent --show-error 'http://127.0.0.1:18080/metrics' \
  | grep '^opsready_failure_injection_enabled 0$'
status="$(curl --silent --show-error --output /tmp/opsready-k8s-failure-check.json \
  --write-out '%{http_code}' \
  'http://127.0.0.1:18080/api/v1/work?fail=true')"
test "$status" = '403'
kubectl -n opsready-dev get deployment/opsready
```

The gauge must be zero, injected failure requests must be forbidden, ordinary smoke
tests must pass, and the alert must resolve after the next evaluation interval.

## Escalation

Escalate immediately to the service and security owners if failure injection is enabled
in production, remotely exposed, changed by an unknown actor, or actively causing
unauthorized errors. Include environment/build labels, configuration, image, rollout
history, source IP information available in logs, request IDs, and the time range.

For an expected local exercise, escalate only if the capability cannot be disabled or
the service fails to recover after restart.

## Follow-up

- Persist the safe value in the source overlay and verify rendered production manifests.
- Identify the actor or automation that changed the setting.
- Review whether local alert routing should use a documented maintenance window rather
  than a permanent silence.
- Add a CI policy test ensuring production renders `false` and a zero delay cap.
- Rotate any exposed environment credentials if investigation finds unrelated secrets
  in the same deployment channel.
