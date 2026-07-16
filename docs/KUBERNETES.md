# Kubernetes design and operations

## Resource ownership map

| Resource | Responsibility | Why it exists |
|---|---|---|
| Namespace | environment boundary | gives policy and cleanup a clear scope |
| generated ConfigMap | non-secret process configuration | separates settings and content hash triggers rollout |
| ServiceAccount | pod identity with token disabled | makes identity explicit without granting API access |
| Deployment | rollout, replacement, replica ownership | stateless replicas need declarative reconciliation |
| Service | stable discovery and load balancing | pod addresses are intentionally ephemeral |
| NetworkPolicy | default-deny traffic policy | least privilege should be visible in source |
| PDB | voluntary-disruption availability floor | maintenance must not evict too much capacity at once |
| HPA | CPU/memory-based replica bounds | expresses scaling intent using defined resource requests |

## Render before applying

Kustomize is used because dev and prod differ in only a few values. Always inspect the
actual objects rather than reviewing patches in isolation:

```bash
OVERLAY=dev make k8s-render > /tmp/opsready-dev.yaml
OVERLAY=prod make k8s-render > /tmp/opsready-prod.yaml
diff -u /tmp/opsready-dev.yaml /tmp/opsready-prod.yaml || true
```

CI additionally runs kubeconform against both renderings. The local
`scripts/validate_repo.py` enforces project-specific controls that a generic schema
cannot: non-root, read-only root, dropped capabilities, seccomp, three probes,
resources, disabled token mount, and ingress/egress NetworkPolicy types.

## Environment differences

| Setting | Development | Production reference | Reason |
|---|---:|---:|---|
| Namespace | `opsready-dev` | `opsready-prod` | prevents accidental cross-environment commands |
| failure injection | enabled | disabled | demos must be possible; production fault surface stays closed |
| maximum delay | bounded demo value | zero | no intentional latency in production |
| replicas/HPA | minimum 2, maximum 3 | minimum 3, maximum 10 | dev retains recovery proof; production adds capacity |
| scheduling | relaxed | stricter zone preference/requirement | dev clusters may lack real zones |
| image pull | local-kind compatible | registry-oriented | dev loads an image; prod promotes a digest |

The production counts and resources are hypotheses. Load and failure tests must tune
them for an actual environment.

## Probe semantics

- `startupProbe` gives initial process startup its own failure budget. Until it passes,
  liveness cannot create a restart loop.
- `readinessProbe` controls Service endpoints. It is sensitive and can remove an
  instance quickly without restarting it.
- `livenessProbe` answers only whether restart is likely to help. It is slower and
  tolerant of brief noise.

All probes use named container ports and explicit timeouts. They do not call the work
endpoint or external dependencies; coupling liveness to a dependency can restart
every healthy process during a dependency outage.

## Rollout behavior

The Deployment uses `maxUnavailable: 0` and `maxSurge: 1`. A new pod must pass startup
and readiness plus `minReadySeconds` before an old pod is removed. This prioritizes
availability and requires temporary capacity for one additional pod.

Apply an approved image digest:

```bash
IMAGE='ghcr.io/OWNER/opsready@sha256:APPROVED_DIGEST'
kubectl apply -k deploy/kubernetes/overlays/prod
kubectl -n opsready-prod set image deployment/opsready "opsready=$IMAGE"
kubectl -n opsready-prod rollout status deployment/opsready --timeout=180s
```

Then port-forward from a trusted workstation and run the same smoke contract:

```bash
kubectl -n opsready-prod port-forward service/opsready 18080:8080 &
BASE_URL=http://127.0.0.1:18080 make verify
```

An organization would normally update the digest in a reviewed environment repository
instead of issuing `set image` imperatively. The command here demonstrates the
artifact contract without inventing a GitOps repository.

## Termination and draining

Kubernetes executes the pre-stop delay before SIGTERM. This creates time for endpoint
removal to propagate. The application then marks itself unready and stops accepting
new work before server shutdown. `terminationGracePeriodSeconds` is longer than both
the propagation delay and application shutdown timeout.

Verify graceful behavior by watching endpoints and logs while deleting one pod:

```bash
kubectl -n opsready-dev get endpointslice -w &
make resilience-test
kubectl -n opsready-dev logs deployment/opsready --tail=100
```

## PDB, HPA, and Deployment interactions

These controllers solve different problems:

- Deployment restores desired replicas after an unexpected loss.
- PDB can block voluntary eviction but cannot prevent a crash, node loss, or manual
  pod deletion.
- HPA writes the Deployment's desired replica count from observed utilization.
- Cluster Autoscaler, if installed, must supply nodes when pods cannot schedule.

The Deployment and overlay manifests deliberately omit `spec.replicas`; the HPA is the
only declarative owner of that field. This prevents reconciliation from resetting a
replica count that the autoscaler changed. Its minimums establish two development and
three production replicas. The resilience script waits for that minimum before starting
the timed failure exercise.

CPU and memory requests are required for the corresponding utilization-based HPA math.
The HPA will show unknown metrics in a basic kind cluster without Metrics Server; that
does not prevent it from enforcing `minReplicas`, which is sufficient for the local
replacement test. It does prevent meaningful utilization-based scaling evidence.

## Network policy

The policy selects only OpsReady pods and declares both ingress and egress control.
It allows the HTTP port from intended namespace-local sources and only the egress the
stateless workload needs. Effective enforcement requires a CNI with NetworkPolicy
support; vanilla kind networking may not enforce every rule. Verify in the target
platform with explicit allowed and denied test pods.

If a production monitoring namespace must scrape metrics, add its stable namespace
labels to a reviewed policy patch rather than opening the port cluster-wide.

## Security context

Both pod and container contexts are explicit. The workload:

- runs as numeric UID/GID 10001 and `runAsNonRoot`;
- uses RuntimeDefault seccomp;
- cannot gain privilege;
- drops every Linux capability;
- has a read-only image filesystem and bounded `/tmp` `emptyDir`;
- does not receive a Kubernetes API token or service-link environment variables.

Inspect a live pod:

```bash
pod="$(kubectl -n opsready-dev get pod -l app.kubernetes.io/name=opsready \
  -o jsonpath='{.items[0].metadata.name}')"
kubectl -n opsready-dev get pod "$pod" -o yaml
kubectl -n opsready-dev exec "$pod" -- python -c \
  'import os; print({"uid": os.getuid(), "gid": os.getgid()})'
```

## Recovery exercises

### Single-pod loss

`make resilience-test` requires at least two running pods, deletes one, waits for the
Deployment, and fails if capacity is not restored. This tests replacement, not PDB.

### Bad image

In a disposable namespace, select a nonexistent digest and observe that old ready
pods remain because zero unavailable is allowed. Capture events, then:

```bash
kubectl -n opsready-dev rollout undo deployment/opsready
kubectl -n opsready-dev rollout status deployment/opsready --timeout=120s
```

### Node loss

In kind, stop a worker container only during a disposable exercise, then verify pods
reschedule to remaining capacity. A real production test must account for zones,
storage, load balancers, and node autoscaling.

## Production prerequisites not supplied by this workload

- a registry repository and admission rule accepting only verified signed digests;
- ingress/load balancer, DNS, TLS certificate automation, and authentication policy;
- Metrics Server and tested autoscaling behavior;
- enforced Pod Security Standards and NetworkPolicy-capable CNI;
- centralized logs and audit retention;
- external monitoring for the monitoring system itself;
- workload identity and secret manager if future routes need secrets;
- multi-zone capacity, quota, cost ownership, and paging integrations.

These belong to a platform/environment repository. Copying placeholder versions here
would make the demo larger without making those controls real.
