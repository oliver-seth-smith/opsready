# Troubleshooting

Start with the smallest failing layer. Do not debug Kubernetes while the native unit
suite is failing.

## `make bootstrap` reports PyYAML missing

The application has no runtime packages, but repository validation parses YAML.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.lock
PATH="$PWD/.venv/bin:$PATH" make check
```

If `venv` is unavailable on Debian/Ubuntu, install the distribution's Python venv
package through your normal managed workstation process.

## Port 8080 is already in use

Identify the listener before stopping anything:

```bash
ss -ltnp | grep ':8080' || true
```

Use a different port for the native path:

```bash
make integration PORT=18080 BASE_URL=http://127.0.0.1:18080
```

For Compose, set `APP_PORT=18080`; smoke with
`BASE_URL=http://127.0.0.1:18080 make verify`.

## Native service does not become ready

```bash
tail -n 100 .runtime/opsready.log
test -f .runtime/opsready.pid && ps -fp "$(cat .runtime/opsready.pid)"
PYTHONPATH=src OPSREADY_LOG_LEVEL=DEBUG python3 -m opsready
```

Common causes are an occupied port or invalid `OPSREADY_*` value. The background
wrapper prints recent logs and removes its PID file after failed startup.

## `make destroy` refuses to stop a PID

This is a safety feature. Inspect the PID and file:

```bash
cat .runtime/opsready.pid
ps -fp "$(cat .runtime/opsready.pid)"
ps -p "$(cat .runtime/opsready.pid)" -o command=
```

Only remove the PID file after proving it is stale or unrelated. Never kill an unknown
process merely to make cleanup pass.

## Smoke test field mismatch

Inspect the actual body and service version:

```bash
curl -i http://127.0.0.1:8080/health/live
curl -s http://127.0.0.1:8080/api/v1/status | python3 -m json.tool
```

This often indicates an old process/image on the port. Destroy it, rebuild without a
stale tag, and confirm `opsready_build_info`.

## Failure demo returns 403

That is correct when injection is disabled. Use only the local/Compose/development
configuration:

```bash
OPSREADY_ENABLE_FAILURE_INJECTION=true make deploy
make failure-demo
```

Never enable it in the production overlay. If it is enabled in production, follow the
[failure-injection runbook](runbooks/failure-injection.md).

## Compose service is unhealthy

```bash
docker compose config
docker compose ps
docker compose logs --tail=200 app
docker inspect --format '{{json .State.Health}}' opsready-app-1 | python3 -m json.tool
```

Compose-generated container names can vary; get the exact ID with
`docker compose ps -q app`. Confirm the health check route matches `/health/live`.
Rebuild after source/package changes: `docker compose up --build --detach --wait`.

## Prometheus target is down

```bash
docker compose exec prometheus wget -qO- http://app:8080/health/ready
docker compose exec prometheus wget -qO- http://app:8080/metrics | head
docker compose logs --tail=200 prometheus app
```

The target must be `app:8080`, not `localhost:8080` from inside Prometheus. Validate
the config with the same promtool command used in CI. Follow
[service down](runbooks/service-down.md) if this is a real service outage.

## Grafana has no dashboard or data source

```bash
docker compose logs --tail=200 grafana
find deploy/observability/grafana -type f -maxdepth 5 -print
curl -fsS http://localhost:3000/api/health | python3 -m json.tool
```

Provisioning and dashboard directories are mounted read-only. A JSON/config error is
reported in Grafana startup logs. Run `make validate` for JSON syntax and panel policy.

## An alert does not fire during the demo

Check in this order:

1. Prometheus target is UP.
2. Request counters changed during the selected time range.
3. The expression returns a value on the Graph page.
4. The configured threshold is crossed.
5. The `for` duration has elapsed without the expression becoming false.

The committed rules favor sustained signals. A short burst can be visible on the
dashboard without reaching pending/firing state. Do not weaken production alert timing
only for a presentation; use a temporary reviewed lab patch.

## Kustomize fails to render

```bash
kubectl version --client
kubectl kustomize deploy/kubernetes/overlays/dev
make validate
```

Use a kubectl version near the CI version. A JSON6902 patch fails when its expected
base path or name no longer exists; render both overlays after every base change.

## kind image is `ImagePullBackOff`

```bash
kind get clusters
docker image inspect opsready:local
kind load docker-image opsready:local --name opsready
kubectl -n opsready-dev get deployment/opsready \
  -o jsonpath='{.spec.template.spec.containers[0].imagePullPolicy}{"\n"}'
kubectl -n opsready-dev describe pod -l app.kubernetes.io/name=opsready
```

The development overlay must use `IfNotPresent` for a kind-loaded image. The cluster
name must match `KIND_CLUSTER`; CI uses `opsready-ci`, while the Makefile defaults to
`opsready`.

## Deployment rollout times out

Collect evidence before rollback:

```bash
kubectl -n opsready-dev get pod -o wide
kubectl -n opsready-dev describe deployment/opsready
kubectl -n opsready-dev describe pod -l app.kubernetes.io/name=opsready
kubectl -n opsready-dev logs deployment/opsready --all-containers --tail=200
kubectl -n opsready-dev get events --sort-by=.lastTimestamp | tail -n 30
```

Typical branches are image pull, invalid config (CrashLoopBackOff), insufficient
capacity (Pending), probe mismatch, or NetworkPolicy/CNI behavior. Use the
[rollback runbook](runbooks/rollback.md) for a user-impacting rollout.

## HPA shows `<unknown>`

The HPA needs Metrics Server plus CPU and memory requests. Both requests are supplied;
a basic kind cluster may not include Metrics Server. The controller can still enforce
`minReplicas`, so this does not block Deployment recovery, but utilization metrics remain
unknown. Install the platform-approved adapter before evaluating autoscaling, then run
load and verify observed behavior rather than trusting the object alone.

## NetworkPolicy appears ineffective in kind

NetworkPolicy enforcement is a CNI capability. Confirm the cluster plugin supports it;
default kind networking may not represent the production CNI. Run explicit allowed and
denied test pods in the target platform. Do not mark the policy effective from YAML
inspection alone.

## CI-only failure cannot be reproduced

Match the CI job's tool version and command shown in `.github/workflows/ci.yml`. For a
containerized linter, run its exact Docker invocation. Download the job's SBOM/SARIF
and cluster diagnostic log where applicable. Check architecture differences if only
one multi-platform release build fails.

If diagnosis changes behavior or an operational assumption, update this guide or the
matching runbook in the same pull request.
