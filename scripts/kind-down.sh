#!/usr/bin/env bash
set -Eeuo pipefail

cluster="${KIND_CLUSTER:-opsready}"
if ! command -v kind >/dev/null 2>&1; then
  printf 'Missing required command: kind\n' >&2
  exit 1
fi

if kind get clusters | grep -Fxq "$cluster"; then
  kind delete cluster --name "$cluster"
else
  printf 'kind cluster %s does not exist; nothing to remove.\n' "$cluster"
fi
