#!/usr/bin/env bash
set -Eeuo pipefail

root_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cluster="${KIND_CLUSTER:-opsready}"
image="${IMAGE:-opsready:local}"
context="kind-$cluster"
version="${OPSREADY_BUILD_VERSION:-${image##*:}}"

for tool in docker kind kubectl; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    printf 'Missing required command: %s\n' "$tool" >&2
    exit 1
  fi
done

docker build --build-arg "VERSION=$version" --tag "$image" "$root_dir"
if ! kind get clusters | grep -Fxq "$cluster"; then
  kind create cluster --name "$cluster" --config "$root_dir/deploy/kind/cluster.yaml"
fi
kind load docker-image "$image" --name "$cluster"

kubectl --context "$context" apply -k "$root_dir/deploy/kubernetes/overlays/dev"
kubectl --context "$context" -n opsready-dev set image deployment/opsready "opsready=$image"
kubectl --context "$context" -n opsready-dev rollout restart deployment/opsready
kubectl --context "$context" -n opsready-dev rollout status deployment/opsready --timeout=120s

kubectl --context "$context" -n opsready-dev port-forward service/opsready 18080:8080 \
  >"${TMPDIR:-/tmp}/opsready-port-forward.log" 2>&1 &
forward_pid=$!
trap 'kill "$forward_pid" 2>/dev/null || true' EXIT
"$root_dir/scripts/wait-for-http.sh" 'http://127.0.0.1:18080/health/ready' 50 0.2
BASE_URL='http://127.0.0.1:18080' "$root_dir/scripts/smoke-test.sh"

printf 'OpsReady is deployed to kind cluster %s.\n' "$cluster"
printf 'Run: kubectl --context %s -n opsready-dev port-forward service/opsready 8080:8080\n' "$context"
