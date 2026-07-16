#!/usr/bin/env bash
set -Eeuo pipefail

root_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
runtime_dir="${RUNTIME_DIR:-$root_dir/.runtime}"
pid_file="$runtime_dir/opsready.pid"
log_file="$runtime_dir/opsready.log"
port="${PORT:-8080}"

mkdir -p "$runtime_dir"

if [[ -f "$pid_file" ]]; then
  existing_pid="$(<"$pid_file")"
  if [[ "$existing_pid" =~ ^[0-9]+$ ]] && kill -0 "$existing_pid" 2>/dev/null; then
    printf 'OpsReady is already running as PID %s.\n' "$existing_pid"
    exit 0
  fi
  rm -f "$pid_file"
fi

printf 'Starting OpsReady on 127.0.0.1:%s ...\n' "$port"
PYTHONPATH="$root_dir/src" \
OPSREADY_HOST="127.0.0.1" \
OPSREADY_PORT="$port" \
OPSREADY_ENVIRONMENT="local" \
OPSREADY_VERSION="${OPSREADY_VERSION:-local}" \
OPSREADY_ENABLE_FAILURE_INJECTION="${OPSREADY_ENABLE_FAILURE_INJECTION:-true}" \
nohup python3 -m opsready >>"$log_file" 2>&1 &
service_pid=$!
printf '%s\n' "$service_pid" >"$pid_file"

if ! "$root_dir/scripts/wait-for-http.sh" "http://127.0.0.1:$port/health/ready" 50 0.2; then
  printf 'OpsReady failed to start. Recent logs:\n' >&2
  tail -n 30 "$log_file" >&2 || true
  kill -TERM "$service_pid" 2>/dev/null || true
  rm -f "$pid_file"
  exit 1
fi

printf 'OpsReady started (PID %s). Logs: %s\n' "$service_pid" "$log_file"
