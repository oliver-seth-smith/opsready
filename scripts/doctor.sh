#!/usr/bin/env bash
set -Eeuo pipefail

required_missing=0

check_required() {
  local command_name="$1"
  local purpose="$2"
  if command -v "$command_name" >/dev/null 2>&1; then
    printf '  [ok]       %-12s %s\n' "$command_name" "$purpose"
  else
    printf '  [missing]  %-12s %s\n' "$command_name" "$purpose"
    required_missing=1
  fi
}

check_optional() {
  local command_name="$1"
  local purpose="$2"
  if command -v "$command_name" >/dev/null 2>&1; then
    printf '  [ok]       %-12s %s\n' "$command_name" "$purpose"
  else
    printf '  [optional] %-12s %s\n' "$command_name" "$purpose"
  fi
}

printf 'Core prerequisites\n'
check_required python3 'application, tests, and load generator'
check_required curl 'health checks and smoke tests'
check_required make 'documented command interface'

if command -v python3 >/dev/null 2>&1; then
  if python3 -c 'import sys; raise SystemExit(sys.version_info < (3, 11))'; then
    printf '  [ok]       %-12s %s\n' 'Python>=3.11' "$(python3 --version 2>&1)"
  else
    printf '  [missing]  %-12s %s\n' 'Python>=3.11' 'upgrade Python to run OpsReady'
    required_missing=1
  fi

  if python3 -c 'import yaml' >/dev/null 2>&1; then
    printf '  [ok]       %-12s %s\n' 'PyYAML' 'repository configuration validation'
  else
    printf '  [missing]  %-12s %s\n' 'PyYAML' 'install requirements-dev.txt to run make validate'
    required_missing=1
  fi
fi

printf '\nOptional deployment tooling\n'
check_optional docker 'container build and Compose observability stack'
check_optional kubectl 'Kustomize rendering and Kubernetes operations'
check_optional kind 'disposable local Kubernetes cluster'
check_optional shellcheck 'additional shell analysis (also runs in CI)'

if (( required_missing != 0 )); then
  printf '\nOne or more core prerequisites are missing. See docs/BUILD-GUIDE.md.\n' >&2
  exit 1
fi

printf '\nCore prerequisites are ready. Optional tools are only needed for their named workflows.\n'
