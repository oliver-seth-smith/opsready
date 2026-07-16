#!/usr/bin/env bash
set -Eeuo pipefail

root_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
base_url="${BASE_URL:-http://127.0.0.1:8080}"

printf 'Phase 1/3: healthy baseline\n'
python3 "$root_dir/scripts/load-test.py" --url "$base_url" \
  --path '/api/v1/work?delay_ms=20' --requests "${HEALTHY_REQUESTS:-80}" --concurrency 10

printf '\nPhase 2/3: latency symptom\n'
python3 "$root_dir/scripts/load-test.py" --url "$base_url" \
  --path '/api/v1/work?delay_ms=350' --requests "${SLOW_REQUESTS:-80}" --concurrency 10

printf '\nPhase 3/3: availability symptom\n'
python3 "$root_dir/scripts/load-test.py" --url "$base_url" \
  --path '/api/v1/work?fail=true' --requests "${FAILED_REQUESTS:-40}" --concurrency 10 \
  --expect-status 503

printf '\nIncident traffic generated. The service is already healthy because injection is request-scoped.\n'

prometheus_url="${PROMETHEUS_URL:-http://127.0.0.1:9090}"
if curl --fail --silent --max-time 2 "$prometheus_url/-/ready" >/dev/null 2>&1; then
  printf 'Waiting for the one-minute alert hold period to prove alert delivery ...\n'
  expected_alerts=$'OpsReadyHighErrorRate\nOpsReadyHighLatency'
  observed_alerts=''
  alert_wait_attempts="${ALERT_WAIT_ATTEMPTS:-20}"
  if [[ ! "$alert_wait_attempts" =~ ^[1-9][0-9]*$ ]]; then
    printf 'ALERT_WAIT_ATTEMPTS must be a positive integer.\n' >&2
    exit 1
  fi
  for (( attempt = 1; attempt <= alert_wait_attempts; attempt += 1 )); do
    alert_payload="$(curl --fail --silent --show-error --max-time 3 \
      "$prometheus_url/api/v1/alerts")"
    observed_alerts="$(python3 -c '
import json
import sys

payload = json.load(sys.stdin)
for alert in payload.get("data", {}).get("alerts", []):
    if alert.get("state") == "firing":
        print(alert.get("labels", {}).get("alertname", ""))
' <<<"$alert_payload")"
    if grep -Fxq 'OpsReadyHighErrorRate' <<<"$observed_alerts" \
      && grep -Fxq 'OpsReadyHighLatency' <<<"$observed_alerts"; then
      printf 'Alert proof passed: high error rate and high latency are firing.\n'
      break
    fi
    sleep "${ALERT_WAIT_INTERVAL_SECONDS:-5}"
  done
  while IFS= read -r expected; do
    if ! grep -Fxq "$expected" <<<"$observed_alerts"; then
      printf 'Expected alert did not fire within the demonstration window: %s\n' "$expected" >&2
      exit 1
    fi
  done <<<"$expected_alerts"
else
  printf 'Prometheus is not reachable at %s; skipping automated alert proof.\n' "$prometheus_url"
fi

printf 'Inspect http://localhost:3000 and http://localhost:9090/alerts, then run make verify.\n'
