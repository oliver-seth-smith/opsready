#!/usr/bin/env bash
set -Eeuo pipefail

namespace="${NAMESPACE:-opsready-dev}"
cluster="${KIND_CLUSTER:-opsready}"
context="${KUBE_CONTEXT:-kind-$cluster}"

if ! command -v kubectl >/dev/null 2>&1; then
  printf 'Missing required command: kubectl\n' >&2
  exit 1
fi

if ! kubectl config get-contexts -o name | grep -Fxq "$context"; then
  printf 'Kubernetes context does not exist: %s\n' "$context" >&2
  exit 1
fi

ready_pods() {
  kubectl --context "$context" --request-timeout=5s -n "$namespace" get pods \
    -l app.kubernetes.io/name=opsready -o json | python3 -c '
import json
import sys

for pod in json.load(sys.stdin)["items"]:
    ready = any(
        condition.get("type") == "Ready" and condition.get("status") == "True"
        for condition in pod.get("status", {}).get("conditions", [])
    )
    if ready and not pod["metadata"].get("deletionTimestamp"):
        print("{} {}".format(pod["metadata"]["name"], pod["metadata"]["uid"]))
'
}

printf 'Waiting for the HPA minimum of two ready, non-terminating pods ...\n'
before=""
before_count=0
for attempt in {1..30}; do
  before="$(ready_pods)"
  before_count="$(grep -c . <<<"$before" || true)"
  if (( before_count >= 2 )); then
    break
  fi
  if (( attempt < 30 )); then
    sleep 2
  fi
done
if (( before_count < 2 )); then
  printf 'Expected at least two ready, non-terminating pods; found %s.\n' "$before_count" >&2
  exit 1
fi

victim="$(awk 'NR == 1 {print $1}' <<<"$before")"
victim_uid="$(awk 'NR == 1 {print $2}' <<<"$before")"
before_uids="$(awk '{print $2}' <<<"$before")"
printf 'Deleting pod/%s (UID %s) to simulate a pod failure ...\n' "$victim" "$victim_uid"
exercise_started=$SECONDS
failure_deadline=$((exercise_started + 120))
remaining=$((failure_deadline - SECONDS))
kubectl --context "$context" --request-timeout=5s -n "$namespace" delete \
  "pod/$victim" --wait=true --timeout="${remaining}s"

while (( SECONDS < failure_deadline )); do
  ready="$(ready_pods)"
  ready_count="$(grep -c . <<<"$ready" || true)"
  replacement_seen=0
  while read -r _ uid; do
    if [[ -n "$uid" ]] && ! grep -Fxq "$uid" <<<"$before_uids"; then
      replacement_seen=1
    fi
  done <<<"$ready"
  if (( ready_count >= 2 && replacement_seen == 1 )); then
    printf 'Resilience test passed: a new ready pod replaced %s within %s seconds.\n' \
      "$victim" "$((SECONDS - exercise_started))"
    exit 0
  fi
  remaining=$((failure_deadline - SECONDS))
  if (( remaining > 0 )); then
    if (( remaining < 2 )); then
      sleep "$remaining"
    else
      sleep 2
    fi
  fi
done

printf 'Deployment did not produce a new ready replacement within 120 seconds.\n' >&2
kubectl --context "$context" --request-timeout=5s -n "$namespace" get pods -o wide >&2
exit 1
