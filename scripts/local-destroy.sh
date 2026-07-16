#!/usr/bin/env bash
set -Eeuo pipefail

root_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
runtime_dir="${RUNTIME_DIR:-$root_dir/.runtime}"
pid_file="$runtime_dir/opsready.pid"

if [[ ! -f "$pid_file" ]]; then
  printf 'OpsReady is not running (no PID file).\n'
  exit 0
fi

service_pid="$(<"$pid_file")"
if [[ ! "$service_pid" =~ ^[0-9]+$ ]]; then
  printf 'Refusing to use invalid PID file: %s\n' "$pid_file" >&2
  exit 1
fi

if ! kill -0 "$service_pid" 2>/dev/null; then
  printf 'Removing stale PID file for %s.\n' "$service_pid"
  rm -f "$pid_file"
  exit 0
fi

process_command="$(ps -ww -p "$service_pid" -o command= 2>/dev/null || true)"
if [[ "$process_command" != *"-m opsready"* ]]; then
  printf 'Refusing to stop PID %s because it is not an OpsReady process.\n' "$service_pid" >&2
  exit 1
fi

printf 'Sending SIGTERM to OpsReady PID %s ...\n' "$service_pid"
kill -TERM "$service_pid"
for _ in {1..150}; do
  if ! kill -0 "$service_pid" 2>/dev/null; then
    rm -f "$pid_file"
    printf 'OpsReady stopped gracefully.\n'
    exit 0
  fi
  sleep 0.1
done

printf 'Grace period expired; sending SIGKILL to PID %s.\n' "$service_pid" >&2
kill -KILL "$service_pid" 2>/dev/null || true
rm -f "$pid_file"
