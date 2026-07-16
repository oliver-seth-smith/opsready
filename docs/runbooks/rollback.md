# Runbook: Roll back an OpsReady release

## Alert meaning and impact

There is no standalone rollback alert. Rollback is a mitigation decision when
`OpsReadyTargetDown`, `OpsReadyNotReady`, `OpsReadyHighErrorRate`, or
`OpsReadyHighLatency` begins immediately after an image or configuration change and a
known-good revision exists.

Rollback intentionally trades the new release's changes for faster service restoration.
OpsReady is stateless, so application data migration compatibility is not a concern in
this project. Image identity still matters: the kind development workflow uses the
mutable local tag `opsready:local`, while a real release should use an immutable digest.

Prometheus commands apply to the Compose observability stack. Kubernetes commands use
the `opsready-dev` namespace.

## Immediate triage and rollback decision

Record alert symptoms and build identity before changing the deployment:

```bash
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=ALERTS{service="opsready",alertstate=~"pending|firing"}' \
  | python3 -m json.tool
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=opsready_build_info{job="opsready"}' \
  | python3 -m json.tool
docker compose ps app
docker inspect "$(docker compose ps --quiet app)" \
  --format 'image={{.Image}} started={{.State.StartedAt}} status={{.State.Status}}'
docker compose logs --since=15m --timestamps app
docker image ls --all --no-trunc opsready
```

For Kubernetes, capture the current template, revisions, ReplicaSets, and logs:

```bash
kubectl -n opsready-dev get deployment/opsready \
  -o jsonpath='{.metadata.generation}{" generation; image="}{.spec.template.spec.containers[0].image}{"\n"}'
kubectl -n opsready-dev rollout history deployment/opsready
kubectl -n opsready-dev get replicasets \
  -l app.kubernetes.io/name=opsready \
  -o custom-columns='NAME:.metadata.name,REVISION:.metadata.annotations.deployment\.kubernetes\.io/revision,DESIRED:.spec.replicas,READY:.status.readyReplicas,CREATED:.metadata.creationTimestamp,IMAGE:.spec.template.spec.containers[0].image'
kubectl -n opsready-dev logs \
  -l app.kubernetes.io/name=opsready \
  --all-containers=true --prefix --since=15m
kubectl -n opsready-dev get events --sort-by=.lastTimestamp
```

Roll back when all of the following are true:

1. User impact or an SLO symptom began with the release.
2. A previously healthy image or Deployment revision is known.
3. Rollback is lower risk than forward-fixing during the incident.
4. The incident commander or service owner records the decision.

## Diagnosis branches

### Kubernetes template revision introduced the failure

Inspect the candidate revision before undoing it:

```bash
BAD_REVISION='<current-revision-number>'
GOOD_REVISION='<known-good-revision-number>'
kubectl -n opsready-dev rollout history deployment/opsready \
  --revision="$BAD_REVISION"
kubectl -n opsready-dev rollout history deployment/opsready \
  --revision="$GOOD_REVISION"
```

Use Deployment rollback only when the good revision refers to a genuinely immutable
image or to a template change whose referenced image bytes have not changed.

### Local kind tag was overwritten

`opsready:local` is mutable. Deployment history can show the same tag for both revisions
even though a later `kind load docker-image` replaced its bytes. Identify a known-good
local Docker image ID before proceeding:

```bash
docker image ls --all --no-trunc opsready
kind get clusters
```

If no known-good image remains locally and no immutable digest was recorded, rollback is
blocked; rebuild the known-good source revision or obtain its published digest.

### Compose image is bad

Compose names its built image `opsready:1.0.0`. A rebuild can move that
tag. Use the image ID captured before deployment or an immutable published digest. Do
not select a dangling image by age alone.

```bash
docker image inspect '<known-good-image-id-or-digest>' \
  --format 'id={{.Id}} created={{.Created}} digests={{json .RepoDigests}}'
```

### Configuration, not image, caused the regression

Compare rendered and live configuration:

```bash
kubectl kustomize deploy/kubernetes/overlays/dev > /tmp/opsready-dev-rendered.yaml
kubectl -n opsready-dev get configmap \
  -l app.kubernetes.io/component=configuration -o yaml
docker compose config > /tmp/opsready-compose-rendered.yaml
git diff -- compose.yaml deploy/kubernetes/base/config.properties \
  deploy/kubernetes/overlays/dev/kustomization.yaml
```

Deployment rollback does not restore a separately changed ConfigMap. Revert the
configuration source or apply an explicit known-good value, then restart the workload.

### Symptoms are unrelated to the release

Node failure, registry failure, host exhaustion, or a scrape-only problem will usually
affect old and new revisions alike. If correlation is weak, use the symptom-specific
runbook rather than introducing another deployment change.

## Mitigation

### Roll back an immutable Kubernetes Deployment revision

Set the reviewed revision number, preview the command, then execute it:

```bash
GOOD_REVISION='<known-good-revision-number>'
kubectl -n opsready-dev rollout undo deployment/opsready \
  --to-revision="$GOOD_REVISION" --dry-run=client
kubectl -n opsready-dev rollout undo deployment/opsready \
  --to-revision="$GOOD_REVISION"
kubectl -n opsready-dev rollout status deployment/opsready --timeout=120s
```

### Roll back the mutable image in local kind

Retag the explicitly reviewed local image ID, load it into the named kind cluster, and
restart the pods:

```bash
KNOWN_GOOD_IMAGE_ID='<sha256:image-id>'
docker image inspect "$KNOWN_GOOD_IMAGE_ID"
docker tag "$KNOWN_GOOD_IMAGE_ID" opsready:local
kind load docker-image opsready:local --name opsready
kubectl -n opsready-dev rollout restart deployment/opsready
kubectl -n opsready-dev rollout status deployment/opsready --timeout=120s
```

### Roll back Compose to a known-good image ID

Retag only an image whose identity was reviewed and recorded:

```bash
KNOWN_GOOD_IMAGE_ID='<sha256:image-id>'
docker image inspect "$KNOWN_GOOD_IMAGE_ID"
docker tag "$KNOWN_GOOD_IMAGE_ID" opsready:1.0.0
docker compose up --detach --no-build --force-recreate app
docker compose ps app
```

For a configuration-only issue, restore reviewed safe values in source, then apply and
restart:

```bash
docker compose config --quiet
docker compose up --detach --no-deps --force-recreate app
kubectl apply -k deploy/kubernetes/overlays/dev
kubectl -n opsready-dev rollout restart deployment/opsready
kubectl -n opsready-dev rollout status deployment/opsready --timeout=120s
```

Never use `kubectl rollout undo` repeatedly without naming the target revision; after an
undo, revision ordering changes and a second blind undo can reintroduce the bad release.

## Verification

For Compose, verify image identity, user paths, and alert symptoms:

```bash
docker inspect "$(docker compose ps --quiet app)" \
  --format 'image_id={{.Image}} status={{.State.Status}}'
BASE_URL='http://127.0.0.1:8080' ./scripts/smoke-test.sh
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=up{job="opsready"}' | python3 -m json.tool
curl --fail --silent --show-error --get \
  'http://127.0.0.1:9090/api/v1/query' \
  --data-urlencode 'query=ALERTS{service="opsready",alertstate="firing"}' \
  | python3 -m json.tool
```

For Kubernetes, confirm the new revision and test through a port-forward:

```bash
kubectl -n opsready-dev rollout history deployment/opsready
kubectl -n opsready-dev get deployment/opsready
kubectl -n opsready-dev get pods \
  -l app.kubernetes.io/name=opsready -o wide
kubectl -n opsready-dev port-forward service/opsready 18080:8080
```

From another terminal:

```bash
BASE_URL='http://127.0.0.1:18080' ./scripts/smoke-test.sh
curl --fail --silent --show-error 'http://127.0.0.1:18080/api/v1/status'
```

Do not declare recovery until desired replicas are ready, smoke tests pass, the expected
image ID or digest is running, and symptom alerts have resolved or are clearly aging out
of their Prometheus windows.

## Escalation

Escalate immediately if no known-good artifact exists, rollback fails to create ready
replicas, configuration and image changes cannot be separated, or impact continues after
the known-good version is restored. Include the rollback decision time, bad and good
identities, commands run, rollout output, logs, events, and Prometheus symptoms.

Escalate mutable-tag ambiguity as a release-process defect. Do not guess which image is
safe during an active incident.

## Follow-up

- Revert or fix the bad change in source so the next deployment does not restore it.
- Record immutable image digests in every release and promotion artifact.
- Annotate deployments with source revision and change reason.
- Add a regression test for the failure and a deployment test for the rollback path.
- Review why pre-deployment checks did not detect the issue.
- Document timeline, decision owner, time to rollback, and time to full alert recovery.
