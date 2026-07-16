SHELL := /usr/bin/env bash
.DEFAULT_GOAL := help

PYTHON ?= python3
PORT ?= 8080
BASE_URL ?= http://127.0.0.1:$(PORT)
IMAGE ?= opsready:local
KIND_CLUSTER ?= opsready
REQUESTS ?= 100
CONCURRENCY ?= 10
LOAD_PATH ?= /api/v1/work?delay_ms=20

.PHONY: help bootstrap doctor unit test lint validate check run deploy verify destroy \
	integration load failure-demo compose-config stack-up stack-down stack-logs \
	k8s-render k8s-validate kind-up kind-down resilience-test clean

help: ## Show the available commands.
	@awk 'BEGIN {FS = ":.*## "; printf "OpsReady targets:\n\n"} /^[a-zA-Z0-9_-]+:.*## / {printf "  %-18s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

bootstrap: ## Check core and optional prerequisites without changing the machine.
	@./scripts/doctor.sh

doctor: bootstrap ## Alias for bootstrap.

unit: ## Run dependency-free unit and HTTP integration tests.
	@PYTHONPATH=src $(PYTHON) -m unittest discover -s tests -p 'test_*.py' -v

test: unit validate ## Run all tests that do not require containers.

lint: ## Run deterministic source, shell, and repository hygiene checks.
	@$(PYTHON) -m compileall -q src tests scripts
	@./scripts/lint_repo.py
	@find scripts -type f -name '*.sh' -exec bash -n {} \;

validate: ## Parse and policy-check YAML/JSON/configuration assets.
	@./scripts/validate_repo.py

check: bootstrap lint test ## Run the same fast checks expected before a pull request.

run: ## Run the service in the foreground.
	@PYTHONPATH=src OPSREADY_PORT=$(PORT) $(PYTHON) -m opsready

deploy: ## Start the dependency-free local background deployment.
	@PORT=$(PORT) ./scripts/local-deploy.sh

verify: ## Smoke-test a running deployment.
	@BASE_URL=$(BASE_URL) ./scripts/smoke-test.sh

destroy: ## Gracefully stop the local background deployment.
	@./scripts/local-destroy.sh

integration: ## Deploy, verify, and clean up the local service.
	@PORT=$(PORT) BASE_URL=$(BASE_URL) ./scripts/local-integration.sh

load: ## Generate bounded traffic; set REQUESTS and CONCURRENCY to tune it.
	@$(PYTHON) ./scripts/load-test.py --url '$(BASE_URL)' --path '$(LOAD_PATH)' \
		--requests '$(REQUESTS)' --concurrency '$(CONCURRENCY)'

failure-demo: ## Generate healthy, slow, and failed requests (failure injection required).
	@BASE_URL=$(BASE_URL) ./scripts/incident-demo.sh

compose-config: ## Validate the Compose model (requires Docker Compose).
	@docker compose config --quiet

stack-up: ## Start the app and complete Prometheus/Grafana/Alertmanager stack.
	@docker compose up --build --detach --wait

stack-down: ## Remove the Compose stack while preserving named monitoring data.
	@docker compose down --remove-orphans

stack-logs: ## Follow application and monitoring logs.
	@docker compose logs --follow --tail=100

k8s-render: ## Render the selected Kustomize overlay (OVERLAY defaults to dev).
	@kubectl kustomize deploy/kubernetes/overlays/$${OVERLAY:-dev}

k8s-validate: ## Render both overlays and run local policy checks without a cluster.
	@kubectl kustomize deploy/kubernetes/overlays/dev >/dev/null
	@kubectl kustomize deploy/kubernetes/overlays/prod >/dev/null
	@./scripts/validate_repo.py

kind-up: ## Build and deploy the image to a disposable kind cluster.
	@IMAGE=$(IMAGE) KIND_CLUSTER=$(KIND_CLUSTER) ./scripts/kind-up.sh

kind-down: ## Delete the disposable kind cluster.
	@KIND_CLUSTER=$(KIND_CLUSTER) ./scripts/kind-down.sh

resilience-test: ## Delete a pod and verify Kubernetes restores capacity.
	@KIND_CLUSTER=$(KIND_CLUSTER) ./scripts/resilience-test.sh

clean: destroy ## Remove generated local files.
	@rm -rf .runtime .pytest_cache build dist
	@find . -type d \( -name __pycache__ -o -name '*.egg-info' \) -prune -exec rm -rf {} +
