#!/usr/bin/env python3
"""Parse configuration and enforce the project's important operational policies."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:
    import yaml
except ImportError:  # pragma: no cover - exercised by doctor on minimal hosts
    print(
        "PyYAML is required for repository validation. Install requirements-dev.txt.",
        file=sys.stderr,
    )
    raise SystemExit(2)


ROOT = Path(__file__).resolve().parents[1]
SKIP_PARTS = {
    ".git",
    ".runtime",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    "artifacts",
    "build",
    "dist",
}


def is_skipped(path: Path) -> bool:
    """Return whether a path is generated state rather than repository input."""
    return any(
        part in SKIP_PARTS or part.endswith(".egg-info") for part in path.parts
    )


def nested(document: dict[str, Any], *keys: str) -> Any:
    value: Any = document
    for key in keys:
        if not isinstance(value, dict) or key not in value:
            raise KeyError(".".join(keys))
        value = value[key]
    return value


def parse_assets(errors: list[str]) -> tuple[list[Path], list[Path]]:
    yaml_files = sorted(
        path
        for path in ROOT.rglob("*")
        if path.is_file()
        and path.suffix in {".yaml", ".yml"}
        and not is_skipped(path)
    )
    json_files = sorted(
        path
        for path in ROOT.rglob("*.json")
        if path.is_file() and not is_skipped(path)
    )
    for path in yaml_files:
        try:
            list(yaml.safe_load_all(path.read_text(encoding="utf-8")))
        except yaml.YAMLError as exc:
            errors.append(f"{path.relative_to(ROOT)}: invalid YAML: {exc}")
    for path in json_files:
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"{path.relative_to(ROOT)}: invalid JSON: {exc}")
    return yaml_files, json_files


def load_yaml(relative: str) -> dict[str, Any]:
    path = ROOT / relative
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise TypeError(f"{relative} must contain a YAML mapping")
    return document


def check_compose(errors: list[str]) -> None:
    relative = "compose.yaml"
    try:
        compose = load_yaml(relative)
        services = nested(compose, "services")
    except (FileNotFoundError, KeyError, TypeError, yaml.YAMLError) as exc:
        errors.append(f"{relative}: cannot inspect Compose model: {exc}")
        return

    expected = {"app", "runbooks", "prometheus", "alertmanager", "grafana"}
    missing = expected - set(services)
    if missing:
        errors.append(f"{relative}: missing services: {', '.join(sorted(missing))}")
    app = services.get("app", {})
    if app.get("read_only") is not True:
        errors.append(f"{relative}: app root filesystem must be read-only")
    if "ALL" not in app.get("cap_drop", []):
        errors.append(f"{relative}: app must drop all Linux capabilities")
    if "no-new-privileges:true" not in app.get("security_opt", []):
        errors.append(f"{relative}: app must set no-new-privileges")
    health_text = json.dumps(app.get("healthcheck", {}))
    if "/health/live" not in health_text:
        errors.append(f"{relative}: app healthcheck must call /health/live")
    for name in expected - {"app"}:
        image = str(services.get(name, {}).get("image", ""))
        if not image or image.endswith(":latest") or ":" not in image:
            errors.append(f"{relative}: {name} image must use an explicit non-latest tag")
    runbooks = services.get("runbooks", {})
    if runbooks.get("read_only") is not True or "ALL" not in runbooks.get("cap_drop", []):
        errors.append(f"{relative}: runbook server must be read-only and drop all capabilities")
    if "127.0.0.1:8001:8000" not in runbooks.get("ports", []):
        errors.append(f"{relative}: runbook server must expose its alert links on loopback port 8001")


def check_kubernetes(errors: list[str]) -> None:
    base = ROOT / "deploy/kubernetes/base"
    documents: dict[str, dict[str, Any]] = {}
    for path in base.glob("*.yaml"):
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        if isinstance(document, dict) and "kind" in document:
            documents[str(document["kind"])] = document

    required = {
        "Namespace",
        "ServiceAccount",
        "Deployment",
        "Service",
        "NetworkPolicy",
        "PodDisruptionBudget",
        "HorizontalPodAutoscaler",
    }
    missing = required - set(documents)
    if missing:
        errors.append(f"Kubernetes base is missing kinds: {', '.join(sorted(missing))}")
        return

    try:
        kustomization = load_yaml("deploy/kubernetes/base/kustomization.yaml")
        generators = kustomization["configMapGenerator"]
    except (FileNotFoundError, KeyError, TypeError, yaml.YAMLError) as exc:
        errors.append(f"Kubernetes base ConfigMap generator is missing: {exc}")
        return
    if not any(generator.get("name") == "opsready-config" for generator in generators):
        errors.append("Kubernetes base must generate the content-hashed opsready-config ConfigMap")

    deployment = documents["Deployment"]
    if "replicas" in deployment.get("spec", {}):
        errors.append("Deployment must omit spec.replicas because the HPA owns that field")

    for overlay in ("dev", "prod"):
        overlay_path = f"deploy/kubernetes/overlays/{overlay}/kustomization.yaml"
        overlay_config = load_yaml(overlay_path)
        for patch in overlay_config.get("patches", []):
            target = patch.get("target", {})
            if target.get("kind") != "Deployment":
                continue
            patch_body = yaml.safe_load(patch.get("patch", ""))
            owns_replicas = False
            if isinstance(patch_body, list):
                owns_replicas = any(
                    operation.get("path") == "/spec/replicas"
                    for operation in patch_body
                    if isinstance(operation, dict)
                )
            elif isinstance(patch_body, dict):
                owns_replicas = "replicas" in patch_body.get("spec", {})
            if owns_replicas:
                errors.append(
                    f"{overlay_path}: Deployment patch must not own HPA-managed replicas"
                )

    try:
        pod_spec = nested(deployment, "spec", "template", "spec")
        container = pod_spec["containers"][0]
        container_security = container["securityContext"]
    except (KeyError, IndexError, TypeError) as exc:
        errors.append(f"Kubernetes Deployment structure is incomplete: {exc}")
        return

    expected_security = {
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "runAsNonRoot": True,
    }
    for key, expected in expected_security.items():
        if container_security.get(key) != expected:
            errors.append(f"Deployment container securityContext.{key} must be {expected}")
    if "ALL" not in nested(container_security, "capabilities", "drop"):
        errors.append("Deployment container must drop all Linux capabilities")
    if pod_spec.get("automountServiceAccountToken") is not False:
        errors.append("Deployment must disable service account token automounting")
    if nested(pod_spec, "securityContext", "seccompProfile", "type") != "RuntimeDefault":
        errors.append("Deployment pod must use RuntimeDefault seccomp")
    for field in ("startupProbe", "readinessProbe", "livenessProbe", "resources"):
        if field not in container:
            errors.append(f"Deployment container is missing {field}")
    probe_text = json.dumps(
        {name: container.get(name) for name in ("startupProbe", "readinessProbe", "livenessProbe")}
    )
    if "/health/live" not in probe_text or "/health/ready" not in probe_text:
        errors.append("Deployment probes must use /health/live and /health/ready")
    if nested(documents["ServiceAccount"], "automountServiceAccountToken") is not False:
        errors.append("ServiceAccount must disable token automounting")
    policy_types = set(nested(documents["NetworkPolicy"], "spec", "policyTypes"))
    if policy_types != {"Ingress", "Egress"}:
        errors.append("NetworkPolicy must explicitly govern ingress and egress")

    prod_text = (ROOT / "deploy/kubernetes/overlays/prod/kustomization.yaml").read_text(encoding="utf-8")
    if "OPSREADY_ENABLE_FAILURE_INJECTION" in prod_text and '"true"' in prod_text:
        errors.append("Production overlay must never enable failure injection")


def check_observability(errors: list[str]) -> None:
    rules_path = ROOT / "deploy/observability/prometheus/rules/opsready-alerts.yml"
    try:
        rules = yaml.safe_load(rules_path.read_text(encoding="utf-8"))
        alert_rules = [rule for group in rules["groups"] for rule in group["rules"] if "alert" in rule]
    except (FileNotFoundError, KeyError, TypeError, yaml.YAMLError) as exc:
        errors.append(f"Prometheus alert rules cannot be inspected: {exc}")
        return
    if len(alert_rules) < 3:
        errors.append("Prometheus must define at least three symptom-based alert rules")
    for rule in alert_rules:
        annotations = rule.get("annotations", {})
        runbook = annotations.get("runbook_url", annotations.get("runbook", ""))
        if not runbook:
            errors.append(f"Alert {rule.get('alert', '<unnamed>')} must link to a runbook")
            continue
        parsed = urlparse(runbook)
        if parsed.hostname != "localhost" or parsed.port != 8001:
            errors.append(
                f"Alert {rule.get('alert', '<unnamed>')} must use the local runbook server"
            )
            continue
        local_runbook = ROOT / "docs/runbooks" / parsed.path.lstrip("/")
        if not local_runbook.is_file():
            errors.append(
                f"Alert {rule.get('alert', '<unnamed>')} links to missing {local_runbook.relative_to(ROOT)}"
            )

    dashboards = list((ROOT / "deploy/observability/grafana/dashboards").glob("*.json"))
    if not dashboards:
        errors.append("Grafana must provision at least one dashboard JSON file")
    for path in dashboards:
        document = json.loads(path.read_text(encoding="utf-8"))
        panels = document.get("panels", [])
        if len(panels) < 4:
            errors.append(f"{path.relative_to(ROOT)}: dashboard needs at least four useful panels")
        panel_ids = [panel.get("id") for panel in panels]
        if len(panel_ids) != len(set(panel_ids)):
            errors.append(f"{path.relative_to(ROOT)}: dashboard panel IDs must be unique")


def check_required_files(errors: list[str]) -> None:
    required = [
        "README.md",
        "docs/BUILD-GUIDE.md",
        "docs/ARCHITECTURE.md",
        "docs/CI-CD.md",
        "docs/OBSERVABILITY-AND-SLOS.md",
        "docs/SECURITY.md",
        "docs/TESTING.md",
        "docs/TROUBLESHOOTING.md",
        ".github/workflows/ci.yml",
        ".github/workflows/release.yml",
        ".github/dependabot.yml",
    ]
    for relative in required:
        if not (ROOT / relative).is_file():
            errors.append(f"missing required project file: {relative}")


def main() -> int:
    errors: list[str] = []
    yaml_files, json_files = parse_assets(errors)
    check_required_files(errors)
    check_compose(errors)
    check_kubernetes(errors)
    check_observability(errors)

    if errors:
        print("Configuration validation failed:", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    print(
        f"Configuration validation passed ({len(yaml_files)} YAML and "
        f"{len(json_files)} JSON files parsed; security/operations policies enforced)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
