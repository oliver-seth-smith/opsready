# Security model

## Scope and security posture

OpsReady is designed for a trusted developer machine, CI runner, and a reference
Kubernetes workload namespace. It has no business data, account system, write route,
or application secret. It must not be exposed directly to the public internet.

Security goals are:

- untrusted HTTP input cannot alter global process state or produce unbounded work;
- the process and container run with minimum practical privilege;
- development fault controls cannot silently enter production;
- pull requests cannot publish artifacts;
- a release artifact can be inventoried, traced to its workflow, and promoted by digest;
- known limitations are explicit enough for a production owner to accept or remediate.

## Assets and trust boundaries

### Assets

- availability of the service and monitoring path;
- integrity of source, CI configuration, container image, Kustomize resources, and
  release digest;
- confidentiality of CI identity tokens and future environment credentials;
- integrity of logs/metrics used for operational decisions;
- developer host and container/Kubernetes administrative sockets.

### Boundaries

1. Untrusted caller input enters the HTTP server.
2. Containers share a local engine and an isolated Compose network.
3. Pods run on cluster nodes and receive network traffic through a Service.
4. GitHub-hosted CI downloads third-party actions, images, and vulnerability data.
5. A release job crosses from repository source into GHCR and Sigstore.

Docker access and cluster-admin kubeconfig are effectively privileged host/environment
access. The scripts do not install tools, alter credential files, or hide this boundary.

## Threat analysis

| Threat | Implemented control | Residual risk / production action |
|---|---|---|
| command/query resource exhaustion or HTTP desynchronization | GET/HEAD only, framed bodies rejected with connection close, at most 10 query fields, delay capped at startup, load tool bounded | stdlib threaded server still needs edge request limits and capacity tests |
| remote fault activation | no admin mutation route; injection must be enabled at startup and applies per request | production admission/policy should reject enabled config |
| metric cardinality denial | normalized route/method/outcome labels, bounded status, no IDs/raw paths in labels | monitor series count after metric changes |
| log injection or secret leakage | JSON encoding, bounded selected headers, query string omitted, generic error responses | client IP/user agent may be personal data; apply retention/access policy |
| container escape/privilege abuse | numeric non-root user, all capabilities dropped, no-new-privileges, read-only root, bounded tmpfs | kernel/container-engine vulnerabilities remain; patch hosts/runtime |
| Kubernetes API credential theft | service-account token automount disabled and no RBAC permissions | future API access must use a dedicated least-privilege role |
| pod lateral movement | ingress/egress NetworkPolicy and namespace separation | effective enforcement depends on CNI; management endpoints need stronger platform policy |
| malicious dependency | zero Python runtime dependencies, exact base version, SBOM, vulnerability scan | base OS and build/action dependencies remain; mirror and digest-pin for high assurance |
| compromised pull request publishes image | PR workflow has no package/OIDC permission; tag workflow is separate | protect tags/main and restrict workflow changes with review/CODEOWNERS |
| artifact substitution | BuildKit provenance, SPDX SBOM, keyless Cosign signature, digest promotion | target cluster must enforce verification/admission; repository only produces evidence |
| committed credential | `.env` ignored, local example contains no usable secret, local scanner plus CI review | add enterprise secret scanning/pre-receive protection |
| monitoring UI takeover | local-only documented credential and no app secret | do not expose ports; production needs TLS, SSO, RBAC, and rotated secret source |

## HTTP controls

- Only GET and HEAD are implemented; every other syntactically valid method returns a
  structured 405 with `Allow`, the normal security headers, metrics, and access log.
- Request bodies and transfer encoding are unsupported. Any body framing returns a
  structured error and closes the connection so unread bytes cannot become a request.
- Unknown routes return structured 404 and a normalized `/not_found` metric label.
- Request IDs must match a short safe character set and maximum length; otherwise a
  random ID is generated.
- Query parsing has a field-count ceiling. Delay values are integers within the
  configured hard maximum. Failure values must be recognized booleans.
- Error responses do not include exception text or tracebacks.
- Responses set request correlation and defensive browser/content headers.
- Access logs omit the query string, which might otherwise capture credentials added
  by a mistaken caller. Logged methods and paths are length-bounded, while unsupported
  methods share one fixed metric label.

The service has no authentication because it exposes no protected data and is a local
lab. That is a deployment boundary, not a claim that unauthenticated public APIs are
safe. A production edge must add TLS, authentication/authorization where needed,
request and connection limits, and denial-of-service controls.

## Container controls

The image creates a dedicated UID/GID 10001 and never switches back to root. Compose
and Kubernetes independently enforce non-root/read-only/capability settings so a future
Dockerfile regression is less likely to weaken runtime.

The image uses a Debian slim base rather than Alpine because compatibility and familiar
patch behavior outweigh a small size difference for this Python workload. Multi-stage
build excludes source-build context and caches from runtime. `.dockerignore` limits
files sent to the engine.

Verify:

```bash
docker build -t opsready:security .
docker inspect opsready:security --format '{{.Config.User}}'
docker run --rm --read-only --cap-drop ALL --security-opt no-new-privileges \
  opsready:security python -c 'import os; print(os.getuid())'
```

Expected UID is 10001 and the application operates without root filesystem writes.

## Kubernetes controls

- pod and container `runAsNonRoot`, fixed UID/GID, and RuntimeDefault seccomp;
- `allowPrivilegeEscalation: false` and drop `ALL` capabilities;
- read-only root with only a size-limited `/tmp` `emptyDir`;
- service links and service-account token automount disabled;
- CPU/memory requests and limits;
- NetworkPolicy declares both ingress and egress restrictions;
- development and production namespaces/config patches are visibly separate;
- production overlay keeps failure injection false and delay zero.

No Kubernetes Secret is included because no value is secret. Base64-encoding a dummy
password would demonstrate the wrong lesson: a Secret manifest committed to Git is
not secret storage. If future behavior needs credentials, use workload identity to an
external manager, synchronize only at runtime, rotate it, and ensure the value cannot
enter logs, metrics, command arguments, or Terraform state.

Recommended production policy gates include Pod Security Standards `restricted`,
signature/provenance admission, allowed registries, digest-only images, resource
requirements, and a policy that rejects enabled failure injection.

## CI and release security

Workflow permissions start at `contents: read`. SARIF upload receives only
`security-events: write`. The tag release alone gets package write and short-lived OIDC
identity. No static registry password or Cosign private key is required.

CI performs:

- deterministic local source and config policy validation;
- ShellCheck and Hadolint;
- Kubernetes schema validation;
- a hardened runtime smoke test;
- a critical vulnerability gate with fixed-issue prioritization;
- an SPDX SBOM;
- a real kind deployment and recovery exercise.

Release uses a signed digest. Verification must bind the certificate to this repository
and `.github/workflows/release.yml`, not merely trust any GitHub Actions identity.

### External-action risk

Versioned action/tool tags improve readability and Dependabot maintenance but are not
content-addressed. A regulated production repository should pin every third-party action
and tool container to a reviewed commit/digest, mirror dependencies, and use isolated
runners. That hardening is recorded as residual risk rather than falsely claimed here.

## Secret handling

Current secret inventory: **none required by the application**.

The Compose Grafana password is an explicit local-only default, is documented publicly,
and protects nothing beyond disposable lab state. Override it through an ignored `.env`
when sharing a host. Do not reuse it anywhere.

If adding a secret:

1. define owner, consumers, rotation interval, and compromise response;
2. store it in an external secret manager;
3. grant retrieval through short-lived workload identity;
4. inject it as a file where supported rather than a command-line argument;
5. prevent it from logs, metrics, traces, crash dumps, images, and build cache;
6. test rotation and revocation;
7. enable repository and CI secret scanning.

## Vulnerability response

| Severity/context | Target response |
|---|---|
| exploitable critical in runtime | stop promotion, patch or mitigate immediately, issue new signed digest |
| high with reachable code/path | triage within one business day and schedule prompt patch |
| high not reachable or unfixed | document evidence, owner, review date, and compensating control |
| medium/low | normal dependency maintenance based on exposure |

Never hide a critical result with a blanket ignore. Scanner exceptions need the CVE,
affected component, reachability evidence, owner, expiration, and removal condition.

## Residual risk register

| Risk | Severity | Owner in adoption | Required treatment |
|---|---|---|---|
| unauthenticated local API/metrics | high if publicly exposed | platform/service owner | private routing plus edge TLS/auth/rate limit |
| public local monitoring credential | high if publicly exposed | observability owner | SSO/RBAC/secret manager; no public ports |
| action/image tags not all digest-pinned | medium | CI platform owner | commit/digest pin and mirror |
| no centralized log retention | medium | observability owner | collector, redaction, access, retention policy |
| NetworkPolicy depends on CNI | medium | cluster owner | enforcement test in every target cluster |
| resource values not load-derived | medium | service owner | capacity and failure testing before launch |
| no signature admission in repo | high for production | cluster security owner | policy verifies identity/provenance at deploy |

## Reporting a vulnerability

Do not open a public issue for a suspected vulnerability. In a hosted copy, enable the
repository's private security-advisory channel and list a monitored security contact.
Include affected version/digest, reproduction, impact, and any known workaround. Do not
include real credentials or personal data.
