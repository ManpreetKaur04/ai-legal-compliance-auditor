PY  := .venv/bin/python
PIP := .venv/bin/pip
LCA := .venv/bin/lca

.PHONY: help venv install demo audit test lint doctor policy clean

help:
	@grep -E '^[a-z-]+:.*?##' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-9s\033[0m %s\n", $$1, $$2}'

venv: ## create the virtualenv
	python3 -m venv .venv

install: venv ## install the package and dev dependencies
	$(PIP) install -q --upgrade pip
	$(PIP) install -q -e ".[dev]"

doctor: ## report what will and will not run in this environment
	$(LCA) doctor

policy: ## print the deterministic/AI merge policy
	$(LCA) policy

demo: ## write the samples and audit the defective one
	$(LCA) samples
	@echo
	-$(LCA) audit samples/defective_agreement.txt

audit: ## audit a contract: make audit FILE=path/to/agreement.pdf
	$(LCA) audit $(FILE)

test: ## run the test suite
	$(PY) -m pytest

lint: ## lint and format check
	.venv/bin/ruff check src tests
	.venv/bin/ruff format --check src tests

clean: ## remove generated samples, reports and the review cache
	rm -rf reports/* samples/* .cache/*
	touch samples/.gitkeep reports/.gitkeep
