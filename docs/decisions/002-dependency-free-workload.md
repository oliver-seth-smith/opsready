# ADR 002: Keep the runtime workload dependency-free

- Status: Accepted
- Date: 2026-07-15

## Context

The application exists to make operational behavior observable and testable. It is not
the product being evaluated. A web framework, metrics SDK, process manager, and large
dependency tree would add version resolution, vulnerability noise, installation time,
and network dependence while contributing little to the DevOps scenarios.

The required behavior is deliberately narrow: a few GET and HEAD endpoints, liveness
and readiness probes, bounded failure and latency injection, structured access logs,
graceful shutdown, request IDs, and Prometheus metrics. Python's standard library can
provide these features for a local lab. The current host can therefore run source and
tests without downloading application packages.

Using a standard-library HTTP server is not the normal choice for an internet-facing
production API. Conversely, presenting the lab workload as a full production
application would blur an important engineering boundary.

## Decision

The OpsReady runtime has no third-party Python dependencies:

- `http.server.ThreadingHTTPServer` supplies the bounded lab HTTP workload;
- `logging`, `json`, and `uuid` supply structured events and request correlation;
- `signal`, `threading`, and explicit readiness state supply graceful shutdown;
- a small, thread-safe internal registry exposes only the Prometheus counter,
  histogram, and gauges the lab requires;
- `unittest` and `urllib` provide dependency-free unit and HTTP tests.

The supported source runtime is Python 3.11 or newer. The container pins its Python base
image and installs the local package into an isolated environment, but the installed
OpsReady package has an empty runtime dependency list.

The implementation must keep metric label values bounded. Routes come from the router,
not arbitrary request paths, and labels must never include request IDs, raw query
strings, client IP addresses, or user agents. Failure injection remains configuration
gated, and production configuration sets both failure enablement and maximum delay to
safe values.

Documentation will call this component a lab workload, not a recommended general-purpose
application server.

## Consequences

Positive consequences:

- Core tests and local execution work without package downloads.
- The runtime software bill of materials is small and easy to inspect.
- Application dependency upgrades cannot distract from platform changes.
- Startup is fast, configuration is centralized, and failure modes remain deterministic.
- Reviewers can read the complete instrumentation and shutdown behavior in the
  repository.

Negative consequences and limitations:

- The team owns the correctness of its limited Prometheus exposition implementation.
- The HTTP server lacks features expected at an internet edge, including TLS
  termination, HTTP/2, sophisticated connection limits, and mature middleware.
- The application should not be expanded into a complex business API on this
  foundation.
- Common framework and OpenTelemetry integrations are not demonstrated.
- Build tooling and the Python container base still have dependencies; the decision is
  about application runtime packages, not a claim that container builds are offline.

The test suite must cover metric rendering, concurrency-sensitive state, configuration
validation, routes, failure gating, and shutdown. Security documentation must preserve
the lab-only boundary.

## Revisit

Revisit this decision when:

- OpsReady receives untrusted internet traffic rather than loopback or cluster-local lab
  traffic;
- the API grows beyond a small deterministic fixture;
- authentication, streaming, WebSockets, or advanced protocol behavior is required;
- the hand-built metric surface expands enough that an official client is safer;
- distributed tracing becomes an accepted project requirement;
- measured load shows the workload, rather than the platform, is invalidating an
  exercise.

At that point, prefer a small, well-supported framework and official telemetry libraries
with pinned dependencies, automated updates, vulnerability scanning, and migration tests.
