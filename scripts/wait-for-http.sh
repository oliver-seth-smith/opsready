#!/usr/bin/env bash
set -Eeuo pipefail

url="${1:-http://127.0.0.1:8080/health/ready}"
attempts="${2:-50}"
interval="${3:-0.2}"

for (( attempt = 1; attempt <= attempts; attempt += 1 )); do
  if curl --fail --silent --show-error --max-time 2 "$url" >/dev/null 2>&1; then
    printf 'Ready: %s\n' "$url"
    exit 0
  fi
  sleep "$interval"
done

printf 'Timed out waiting for %s after %s attempts.\n' "$url" "$attempts" >&2
exit 1
