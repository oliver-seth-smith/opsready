#!/usr/bin/env bash
set -Eeuo pipefail

base_url="${BASE_URL:-http://127.0.0.1:8080}"
tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"' EXIT

assert_json_field() {
  local file="$1"
  local field="$2"
  local expected="$3"
  python3 - "$file" "$field" "$expected" <<'PY'
import json
import sys

document = json.load(open(sys.argv[1], encoding="utf-8"))
actual = document
for key in sys.argv[2].split("."):
    actual = actual[key]
if str(actual).lower() != sys.argv[3].lower():
    raise SystemExit(f"expected {sys.argv[2]}={sys.argv[3]!r}, got {actual!r}")
PY
}

printf 'Smoke-testing %s\n' "$base_url"

curl --fail --silent --show-error --max-time 3 \
  "$base_url/health/live" -o "$tmp_dir/live.json"
assert_json_field "$tmp_dir/live.json" status alive

curl --fail --silent --show-error --max-time 3 \
  "$base_url/health/ready" -o "$tmp_dir/ready.json"
assert_json_field "$tmp_dir/ready.json" status ready

curl --fail --silent --show-error --max-time 3 \
  -H 'X-Request-ID: smoke-test-request' \
  -D "$tmp_dir/status.headers" \
  "$base_url/api/v1/status" -o "$tmp_dir/status.json"
assert_json_field "$tmp_dir/status.json" service opsready
# curl writes HTTP headers with CRLF. A fixed-string check is portable across GNU
# and BSD grep without pretending that ``\r`` is a shared regular-expression escape.
grep -Fqi 'X-Request-ID: smoke-test-request' "$tmp_dir/status.headers"

curl --fail --silent --show-error --max-time 3 \
  "$base_url/api/v1/work" -o "$tmp_dir/work.json"
assert_json_field "$tmp_dir/work.json" status completed

curl --fail --silent --show-error --max-time 3 \
  "$base_url/metrics" -o "$tmp_dir/metrics.txt"
grep -q '^opsready_http_requests_total' "$tmp_dir/metrics.txt"
grep -q '^opsready_build_info' "$tmp_dir/metrics.txt"

status_code="$(curl --silent --output "$tmp_dir/not-found.json" --write-out '%{http_code}' \
  --max-time 3 "$base_url/this-route-does-not-exist")"
if [[ "$status_code" != '404' ]]; then
  printf 'Expected the negative-path check to return 404; got %s.\n' "$status_code" >&2
  exit 1
fi

printf 'Smoke test passed: probes, API, metrics, request path, and 404 behavior are healthy.\n'
