# CI/CD, artifact integrity, and promotion

## Delivery principles

1. Pull requests prove source, configuration, artifact, and deployment behavior before
   merge.
2. Release builds happen once. Environments promote the resulting digest; they do not
   rebuild source.
3. CI begins read-only. A job receives write or identity permissions only for its
   explicit output.
4. A failed verification blocks promotion. It is never converted to a warning merely
   to make a pipeline green.
5. Rollback selects a previously verified digest and is followed by the same smoke
   contract as deployment.

## Pull-request pipeline

`.github/workflows/ci.yml` is triggered for pull requests and main-branch pushes.
Superseded runs on the same ref are cancelled so stale results do not consume runner
capacity.

```mermaid
flowchart LR
  Change[Pull request] --> Quality[Python 3.11-3.13 tests]
  Change --> Config[Config and policy checks]
  Quality --> Image[Build + hardened smoke]
  Image --> Scan[Trivy + SPDX SBOM]
  Config --> Kind[kind deployment]
  Scan --> Kind
  Kind --> Recovery[delete pod + recover]
  Recovery --> Merge[protected merge]
```

| Job | Evidence produced | Why it is separate |
|---|---|---|
| `quality` | compile, hygiene, unit/HTTP tests, YAML/JSON policy on three Python versions | fastest and best failure localization |
| `configuration` | Compose model, Hadolint, ShellCheck, promtool/amtool, Kustomize render, Kubernetes schema | validates deployable configuration with native specialist tools |
| `container` | one image starts hardened, passes smoke, has no known fixed critical issue, emits SPDX SBOM | validates artifact rather than source alone |
| `kubernetes` | image rolls out in a disposable cluster, passes smoke, and recovers from pod deletion | proves controller/resource interactions |

The Kubernetes job depends on both the configuration and image paths. On failure it
collects objects, descriptions, events, and logs before the disposable runner exits.

## Why local and CI commands match

CI invokes `make lint`, `make test`, and scripts under `scripts/` rather than embedding
different application tests in workflow YAML. Developers can reproduce those checks:

```bash
make check
make integration
```

Specialist checks run in versioned containers in CI because installing a collection of
global linters is unnecessary for the core path. This also records tool versions near
their use. Docker, Prometheus, Grafana, Alertmanager, kubeconform, ShellCheck, and
Hadolint versions must be updated through reviewed dependency changes.

## Required repository settings

The workflow cannot enforce GitHub repository policy by itself. Configure a ruleset for
`main` with:

- pull requests required, including one approving reviewer;
- dismissal of stale approvals after new commits;
- code-owner review when ownership is introduced;
- successful `quality`, `configuration`, `container`, and `kubernetes` checks;
- branch up-to-date requirement before merge;
- no force pushes or branch deletion;
- signed commits/tags if required by organization policy;
- administrator bypass limited to audited break-glass use.

Enable GitHub Advanced Security/SARIF ingestion if available. If it is not available,
retain the Trivy artifact/log and keep its non-zero critical-severity gate.

## Release pipeline

A semantic Git tag triggers `.github/workflows/release.yml`. Before publish, a read-only
job requires the tag, `pyproject.toml`, and source version to match, proves the commit is
reachable from protected `main`, and reruns source/lifecycle acceptance. Branch builds
cannot publish. The publish job alone receives:

- `packages: write` to publish GHCR content;
- `id-token: write` for short-lived Sigstore identity;
- `attestations: write` for provenance metadata;
- `contents: read`, not repository write.

Buildx produces amd64 and arm64 manifests, OCI metadata, maximum-mode provenance, and
an SBOM. The workflow pulls that exact digest, runs the common hardened smoke contract
for both platform manifests (arm64 through QEMU), and scans the candidate with Trivy
before it receives the repository's Cosign signature or promotion manifest. Cosign signs
`ghcr.io/OWNER/REPOSITORY@sha256:DIGEST` using GitHub's OIDC identity. The digest string
becomes the `opsready-image-digest` workflow artifact.

```mermaid
sequenceDiagram
  participant Maintainer
  participant GitHub
  participant BuildKit
  participant GHCR
  participant Sigstore
  Maintainer->>GitHub: push reviewed vX.Y.Z tag
  GitHub->>BuildKit: build source once
  BuildKit->>GHCR: push platforms + SBOM + provenance
  GitHub->>Sigstore: exchange OIDC token for short-lived certificate
  GitHub->>GHCR: attach signature to digest
  GitHub-->>Maintainer: immutable digest artifact
```

No reusable private signing key is stored in GitHub secrets. The identity policy at
verification time must restrict repository, workflow path, ref, and OIDC issuer.

## Promotion model

This repository stops at a signed artifact because it has no authority over an actual
organization cluster. A target-environment repository or deployment job should:

1. consume the recorded digest;
2. verify Cosign identity and provenance policy;
3. update a reviewed environment reference to that digest;
4. deploy to staging without rebuilding;
5. run `scripts/smoke-test.sh` plus environment checks;
6. require a protected production approval;
7. update production to the same digest;
8. watch rollout and SLO signals through the defined observation window.

Recommended GitHub environments are `staging` and `production`. Production should
require a reviewer who did not author the change, restrict deployment branches/tags,
and issue cloud/cluster credentials through workload identity rather than a stored
kubeconfig.

## Versioning

Use semantic versions for the lab workload:

- patch: compatible bug, documentation, or operational correction;
- minor: backward-compatible route/metric/config capability;
- major: incompatible API, metric, environment variable, or deployment contract.

Metrics and alert expressions are an API. Renaming a label requires dashboard, rule,
runbook, and compatibility review. Configuration removals need at least one documented
deprecation release.

## Roll forward and rollback

Roll forward is preferred when a small safe patch is already reviewed, because it
preserves audit history. Roll back immediately when availability or integrity is at
risk and diagnosis is uncertain.

```bash
kubectl -n opsready-prod rollout history deployment/opsready
kubectl -n opsready-prod rollout undo deployment/opsready
kubectl -n opsready-prod rollout status deployment/opsready --timeout=180s
kubectl -n opsready-prod port-forward service/opsready 18080:8080 &
BASE_URL=http://127.0.0.1:18080 make verify
```

For strict digest control, explicitly set the last approved digest instead of relying
on retained Deployment history. Record the incident/change identifier and digest in
the deployment system. Follow [Rollback](runbooks/rollback.md).

Application rollback and data rollback are different operations. OpsReady is
stateless, so there is no data schema or restore claim. A stateful service would need
backward-compatible migrations, separate RPO/RTO, and a tested restore path before
this deployment model was sufficient.

## Supply-chain controls and residual risk

Implemented controls:

- minimal, exact-version Python base and zero runtime packages;
- dependency-update automation;
- Hadolint/ShellCheck/config/schema gates;
- critical vulnerability gate and generated SPDX SBOM;
- BuildKit provenance and keyless digest signature;
- minimal workflow permissions and no publish permission on pull requests;
- one artifact digest across target environments.

Residual risk:

- public GitHub Actions and tool image version tags are not all commit/digest pinned;
- public runners and registries remain external trust dependencies;
- QEMU proves arm64 execution semantics, not native-hardware performance or integration;
- this repository does not provide an admission controller that requires signature;
- scanner databases can lag or report false negatives.

A higher-assurance environment should mirror dependencies, pin every external action
and image by reviewed digest, verify attestations at admission, run isolated runners,
and retain signed evidence according to policy.

## Release failure handling

| Failure | Response |
|---|---|
| tests/config fail | fix in a branch; do not tag |
| one platform build fails | publish no release; fix and create a new patch tag |
| exact platform smoke fails | leave the candidate unsigned and unpromoted; diagnose and issue a new version |
| exact digest fails vulnerability policy | leave it unsigned and unpromoted; patch and issue a new version |
| push succeeds but signing fails | do not promote; repair identity/signing and issue a new version |
| SBOM/provenance absent | treat artifact as incomplete; do not deploy |
| staging smoke fails | hold production; inspect logs/metrics and roll staging back |
| production SLO burns | stop promotion, roll back approved digest, begin incident runbook |

Never move a published semantic tag to new source. Immutability makes investigation
and rollback trustworthy.
