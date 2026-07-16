#!/usr/bin/env bash
set -Eeuo pipefail

root_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
trap '"$root_dir/scripts/local-destroy.sh" >/dev/null 2>&1 || true' EXIT

PORT="${PORT:-8080}" "$root_dir/scripts/local-deploy.sh"
BASE_URL="${BASE_URL:-http://127.0.0.1:${PORT:-8080}}" "$root_dir/scripts/smoke-test.sh"
"$root_dir/scripts/local-destroy.sh"
trap - EXIT
printf 'Local deployment lifecycle completed successfully.\n'
