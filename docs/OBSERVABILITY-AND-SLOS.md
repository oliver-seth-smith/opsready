# Observability, SLOs, and the incident demonstration

## Operational questions first

The telemetry exists to answer five questions quickly:

1. Is the service reachable and ready?
2. Are callers receiving errors?
3. Are successful requests fast enough?
4. Is the current version/environment what we expected?
5. Is a synthetic failure gate enabled where it should not be?

Metrics, logs, dashboard panels, alerts, and runbooks map to those questions. There is
no metric merely because it was easy to expose.

## Telemetry contract

### Metrics

| Metric | Type | Use |
|---|---|---|
| `opsready_http_requests_total{method,route,status}` | counter | throughput and 5xx ratio |
| `opsready_http_request_duration_seconds{method,route,outcome}` | histogram | latency distribution and p95 |
| `opsready_http_requests_in_progress` | gauge | current concurrency/saturation clue |
| `opsready_ready` | gauge | process routing state |
| `opsready_process_uptime_seconds` | gauge | restarts and process age |
| `opsready_failure_injection_enabled` | gauge | unsafe production configuration signal |
| `opsready_build_info{service,version,environment}` | gauge | deployment correlation |

Routes are normalized to a fixed set (`/api/v1/work`, probes, metrics, and bounded
fallbacks). Status is numeric; supported methods retain their name and every other
method becomes `UNSUPPORTED`. Request ID, raw target, user agent, and client IP never
become labels.

### Logs

One JSON object is written per request with UTC timestamp, severity, event,
`request_id`, bounded method/path, normalized route, status, duration, response bytes,
bounded user agent, and client address. Internal exceptions log only their type at the HTTP
boundary; response bodies do not leak stack traces.

Container stdout is the log transport boundary. Compose uses the engine's log driver;
Kubernetes exposes logs to the cluster's collector. A real platform should attach its
standard collector, retention, redaction, and access policy. Loki was intentionally
not bundled because a second storage/query system would not improve this lab's alert
and recovery proof.

### Traces

Distributed tracing is not included because there is one in-process service and no
downstream call. Request IDs provide local correlation. Add OpenTelemetry when a
request crosses process boundaries; sampling and propagation policy should follow the
organization's telemetry platform.

## Service-level objectives

These are demonstration objectives and must be recalibrated from real usage before a
production launch.

### Availability SLO

**Objective:** 99.9% of `/api/v1/work` requests return a non-5xx response over a
rolling 30-day window.

```promql
1 - (
  sum(increase(opsready_http_requests_total{route="/api/v1/work",status=~"5.."}[30d]))
  /
  clamp_min(sum(increase(opsready_http_requests_total{route="/api/v1/work"}[30d])), 1)
)
and
sum(increase(opsready_http_requests_total{route="/api/v1/work"}[30d])) > 0
```

At continuous traffic this permits 0.1% failed requests. The familiar time equivalent
is about 43 minutes 50 seconds in 30 days, but request-based accounting is authoritative.
No-traffic periods do not manufacture perfect availability.

### Latency SLO

**Objective:** at least 95% of successful `/api/v1/work` requests complete within
250 ms over a rolling 30-day reporting window.

```promql
sum(increase(
  opsready_http_request_duration_seconds_bucket{
    route="/api/v1/work",outcome="success",le="0.25"
  }[30d]
))
/
clamp_min(sum(increase(
  opsready_http_request_duration_seconds_count{
    route="/api/v1/work",outcome="success"
  }[30d]
)), 1)
and
sum(increase(
  opsready_http_request_duration_seconds_count{
    route="/api/v1/work",outcome="success"
  }[30d]
)) > 0
```

The bounded `outcome` label separates success from error without exposing raw status or
exception values. Availability still accounts for failures, while fast failures cannot
make the successful-request latency SLI look healthier.

### Recovery objective

**Objective:** restore the desired ready pod count within two minutes after a single
pod loss in the local Kubernetes exercise. `make resilience-test` enforces the timeout.

There is no application-data RPO because the service is stateless. Monitoring volumes
are disposable lab history, not business records.

## Error-budget policy

For a real 30-day production window:

| Budget consumed | Delivery response |
|---:|---|
| under 25% | normal feature and reliability work |
| 25–50% | review top contributors and schedule corrective work |
| 50–100% | restrict risky changes; prioritize known reliability fixes |
| over 100% | freeze nonessential releases until service and prevention work recover |

An incident owner may override the policy for a security fix or a change demonstrably
required to restore reliability. Record the reason.

## Alert design

Alerts are symptom-first and have a sustained `for` duration to reduce single-scrape
noise:

| Alert | Meaning | Primary runbook |
|---|---|---|
| `OpsReadyTargetDown` | Prometheus cannot scrape an instance | [Service down](runbooks/service-down.md) |
| `OpsReadyNotReady` | process is alive but should not receive traffic | [Not ready](runbooks/not-ready.md) |
| `OpsReadyHighErrorRate` | 5xx ratio is materially burning availability | [High error rate](runbooks/high-error-rate.md) |
| `OpsReadyHighLatency` | p95 work latency is above the response objective | [High latency](runbooks/high-latency.md) |
| `OpsReadyFailureInjectionEnabled` | controlled fault capability is active | [Failure injection](runbooks/failure-injection.md) |

The 5% error threshold is a 50x burn rate against a 0.1% availability budget; its
one-minute hold makes it a fast severe-symptom signal, while the 30-day SLI remains the
authoritative budget record.

The Compose stack serves the source-controlled Markdown on loopback port 8001, so each
`runbook_url` is clickable without first publishing this repository at a placeholder
GitHub location.
Production rules must replace these loopback URLs with the team's durable, access-
controlled runbook site.

Low CPU is not proof of health, and high CPU alone is not proof of user impact. Resource
telemetry belongs on a supporting dashboard, while paging starts from reachability,
errors, latency, and budget burn. The local Alertmanager receiver keeps alerts in its
UI; a production platform must route critical signals to an owned paging service.

## Dashboard design

Grafana provisioning loads a dashboard with:

- target state and ready state;
- request throughput;
- 5xx percentage;
- p95 request duration;
- in-progress work;
- process uptime/restart clues;
- deployed build information;
- active failure-injection state.

Every panel is backed by source-controlled JSON. Time range and refresh are viewer
settings, not hidden installation steps.

## Run the incident demonstration

Start the full stack and establish a passing baseline:

```bash
make stack-up
make verify
```

Open Grafana, Prometheus's Alerts page, and Alertmanager. Then:

```bash
make failure-demo
```

The generator reports count, rate, status distribution, and p50/p95/p99/max for each
phase:

1. healthy 20 ms work;
2. slow 350 ms work;
3. explicit 503 work.

The endpoint's failure behavior is request-scoped. No remote admin endpoint changes
global process state, and normal requests are healthy immediately after phase 3.

```bash
make verify
```

### What to narrate in a review

1. Show that request rate increases before claiming an error ratio is meaningful.
2. Correlate p95 and 5xx panels with the exact generator phases.
3. Open the matching runbook from the alert annotation.
4. Compare `opsready_build_info` with the intended deployment.
5. Prove recovery with a normal smoke test, not simply an empty alert page.

## Query cookbook

Request rate by route:

```promql
sum by (route) (rate(opsready_http_requests_total[5m]))
```

5xx ratio:

```promql
sum(rate(opsready_http_requests_total{status=~"5.."}[5m]))
/
clamp_min(sum(rate(opsready_http_requests_total[5m])), 0.001)
```

p95 by route:

```promql
histogram_quantile(
  0.95,
  sum by (le, route) (rate(
    opsready_http_request_duration_seconds_bucket{outcome="success"}[5m]
  ))
)
```

Unexpected restart or recent rollout clue:

```promql
opsready_process_uptime_seconds < 300
```

Deployed versions:

```promql
opsready_build_info
```

## Validation and maintenance

CI runs `promtool check config`, which also reads rule files, and parses the Grafana
JSON. The local validator requires a runbook annotation on every alert and a useful
minimum panel set. After any metric change:

1. update unit tests for exposition;
2. update rules and dashboard queries;
3. update this telemetry contract and relevant runbooks;
4. run `make check`;
5. run Compose and the incident demonstration;
6. inspect for cardinality growth before production.
