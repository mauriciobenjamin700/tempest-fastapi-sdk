# tempest-fastapi-sdk — developer & release automation.
#
# Run `make` (or `make help`) to see every target.
# Override defaults: `make release VERSION=0.2.0`.

PACKAGE := tempest_fastapi_sdk
PYTHON_VERSION := 3.12

.DEFAULT_GOAL := help
.PHONY: help install sync clean test test-changed test-guards test-cov test-model test-gpu cov lint fix fmt fmt-check type check ci build smoke release publish tag version docs docs-serve docs-build docs-deploy

help: ## List available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

## ---------- setup ----------

install: ## Sync dependencies with all extras (auth, email, upload)
	uv sync --all-extras

sync: install ## Alias for `install`

## ---------- code quality ----------

# The suite runs across every core (pytest-xdist, from the `[tests]` extra)
# and without coverage. Measured on 2026-10-09, 12 cores: 12 262 tests in
# 4m44s with `-n 12 --no-cov`, against ~36 min serial under coverage. The
# coverage report lives in `test-cov`. Tests run only here: the repository
# has no CI at all since 2026-11-09 (`make publish` uploads from this machine).
#
# One BLAS/OpenMP thread per worker: each of the N workers otherwise opens a
# pool the size of the machine (numpy, scipy, sklearn, torch, onnxruntime),
# N x N threads on N cores. Measured on 12 cores, two runs each: 2m52s and
# 2m50s with the cap, against 3m15s-3m38s without. `worksteal` hands a slow
# worker's queue to idle ones, so the 20-40 s tests (mypy runs, docs guards)
# stop leaving cores idle at the end. `-n logical`, not `-n auto`: with psutil
# installed `auto` counts physical cores (6 of 12 here) -- 4m11s against
# 2m14s on the same code.
# Hundreds of tests write a SQLite file, and every commit of each waits for the
# disk: with 24 workers a fixture that takes 0.5 s alone took 20 s. In RAM the
# auth and CLI tests went from 309 s to 130 s on a loaded machine (2026-12-26).
RAM_TMP := $(shell test -w /dev/shm && echo /dev/shm)
TEST_TMP := $(if $(RAM_TMP),TMPDIR=$(RAM_TMP),)

PYTEST_PARALLEL := $(TEST_TMP) OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 \
	uv run pytest -n logical --dist worksteal -p no:cacheprovider

test: ## Run pytest in parallel, without coverage
	$(PYTEST_PARALLEL)

test-changed: ## Run only the tests near what changed since origin/main (while editing; not the gate)
	@files=$$(uv run python scripts/changed_tests.py) && \
		if [ -z "$$files" ]; then echo "nothing changed"; else $(PYTEST_PARALLEL) -q $$files; fi

test-guards: ## Run the guards at the root of tests/
	$(PYTEST_PARALLEL) -q tests/test_*.py

test-cov: ## Run pytest in parallel with the coverage report
	$(PYTEST_PARALLEL) --cov=$(PACKAGE) --cov-report=term-missing

# The Python matrix the old CI used to run. Each version gets its own venv outside
# the repository (an in-repo `.venv-3.x` would ship in the sdist), synced
# from the committed lock with every extra.
MATRIX_PYTHONS := 3.12 3.13 3.14
MATRIX_VENVS := $(HOME)/.cache/tempest-fastapi-sdk/venvs

.PHONY: test-matrix
test-matrix: ## Run the suite on every supported Python this tree has not passed on yet
	@tree=$$(uv run python scripts/tested_tree.py current) || exit 1; \
	for v in $(MATRIX_PYTHONS); do \
		if uv run python scripts/tested_tree.py passed $$v; then \
			echo "== Python $$v: this tree already passed"; continue; \
		fi; \
		echo "== Python $$v"; \
		UV_PROJECT_ENVIRONMENT=$(MATRIX_VENVS)/$$v uv sync --locked --all-extras --group docs --python $$v --quiet || exit 1; \
		$(TEST_TMP) OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 \
		UV_PROJECT_ENVIRONMENT=$(MATRIX_VENVS)/$$v uv run --no-sync python -m pytest -n logical --dist worksteal -p no:cacheprovider -q || exit 1; \
		[ -z "$$tree" ] || uv run python scripts/tested_tree.py remember $$tree $$v; \
	done

test-model: ## Run opt-in model smoke tests (downloads tiny weights on first run)
	uv run pytest -m model

test-gpu: ## Run GPU tests (needs CUDA; skipped without a GPU)
	uv run pytest -m gpu

.PHONY: test-docker
test-docker: ## Run tests that start a real container (needs a docker daemon)
	uv run pytest -m docker

.PHONY: test-network
test-network: ## Run tests that reach a real third-party endpoint (needs internet)
	uv run pytest -m network

cov: ## Open the last coverage HTML report (run `pytest --cov-report=html` first)
	@command -v xdg-open >/dev/null && xdg-open htmlcov/index.html || open htmlcov/index.html

lint: ## Run ruff lint
	uv run ruff check .

fix: ## Apply every ruff autofix + format (imports, quotes, whitespace, unused)
	uv run ruff check --fix .
	uv run ruff format .

fmt: ## Auto-format with ruff
	uv run ruff format .

fmt-check: ## Verify formatting without modifying files
	uv run ruff format --check .

type: ## Run mypy in strict mode
	uv run mypy $(PACKAGE)

check: ## Run every gate (lint + format check + mypy + tests) and record the tree that passed
	@tree=$$(uv run python scripts/tested_tree.py current) && \
		$(MAKE) lint fmt-check && \
		$(MAKE) -j2 type test && \
		uv run python scripts/tested_tree.py remember $$tree

ci: check build smoke ## Every local gate plus the packaging smoke (there is no remote CI)

## ---------- supply chain ----------

# The audit reads the *committed* resolution: `uv export --locked` refuses a
# lock that no longer satisfies pyproject.toml instead of re-resolving, and
# every extra is exported because the SDK ships them all. `--disable-pip
# --no-deps` audits the pinned list as-is (no pip resolve), which is what
# keeps a warm run around one second; a cold run measured ~22 s.
# `--strict` fails when a package cannot be audited at all, so a lookup
# failure never reads as "no advisories".
#
# Every ignored ID below is a decision, not a silence. Revisit each one when
# its blocker moves:
#
# chromadb 1.5.9 (newest on PyPI on 2026-10-09; no fixed version exists).
#   All four target the Chroma *server* -- its HTTP collection endpoints and
#   SimpleRBACAuthorizationProvider. The SDK only opens the embedded
#   PersistentClient / EphemeralClient (genai/rag/chroma.py) and never
#   starts or exposes that server.
#   PYSEC-2026-311, PYSEC-2026-3813, PYSEC-2026-3814, PYSEC-2026-3815
#
# orjson 3.13.0 (newest on PyPI on 2026-12-18; no fixed version exists).
#   Memory-safety and key-collision bugs in orjson.loads()/dumps(). The SDK
#   never imports orjson: it reaches the lock only through chromadb, under
#   the [genai-chroma] extra (`uv tree --invert --package orjson`), and the
#   wheel pins nothing, so a consumer resolves whatever orjson PyPI serves
#   either way. Drop these IDs as soon as a fixed orjson is published.
#   PYSEC-2026-4403, PYSEC-2026-4404, PYSEC-2026-4405, PYSEC-2026-4406
#
# pillow 13.0.0 (newest on PyPI on 2026-12-21; no fixed version exists).
#   INT32_MIN divided by -1 in ImageMath's integer divide/modulo raises SIGFPE.
#   Neither the SDK, the tempest_* packages nor ort-vision-sdk call ImageMath
#   (`grep -rln ImageMath` over the package and their installed sources), and
#   the wheel pins nothing, so a consumer resolves whatever pillow PyPI serves
#   either way. Drop this ID as soon as a fixed pillow is published.
#   CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9)
PIP_AUDIT_VERSION := 2.10.1
AUDIT_IGNORE := \
	PYSEC-2026-311 PYSEC-2026-3813 PYSEC-2026-3814 PYSEC-2026-3815 \
	PYSEC-2026-4403 PYSEC-2026-4404 PYSEC-2026-4405 PYSEC-2026-4406 \
	CVE-2026-137940
AUDIT_ARGS ?=

.PHONY: audit
audit: ## Fail on any known advisory in the locked resolution (all extras, pip-audit)
	@req=$$(mktemp) && \
		uv export --locked --quiet --all-extras --no-dev --no-hashes --no-emit-project \
			--format requirements-txt -o "$$req" && \
		uvx pip-audit@$(PIP_AUDIT_VERSION) -r "$$req" --disable-pip --no-deps --strict \
			--progress-spinner off $(foreach id,$(AUDIT_IGNORE),--ignore-vuln $(id)) $(AUDIT_ARGS); \
		status=$$?; rm -f "$$req"; exit $$status

## ---------- packaging ----------

build: ## Build sdist + wheel into dist/
	rm -rf dist
	uv build

.PHONY: bench bench-quick
bench: ## Full SDK benchmark (long; needs oha + docker). ARGS="--areas http" narrows it
	uv run --locked --extra postgres python -m scripts.bench.run $(ARGS)

bench-quick: ## Smoke pass of the benchmark harness (minutes)
	uv run --locked --extra postgres python -m scripts.bench.run --quick $(ARGS)

smoke: build ## Install the freshly built wheel in a clean venv and import the top-level surface
	@rm -rf /tmp/$(PACKAGE)-smoke
	uv venv --python $(PYTHON_VERSION) /tmp/$(PACKAGE)-smoke
	uv pip install --python /tmp/$(PACKAGE)-smoke/bin/python --quiet "$$(ls dist/*.whl)[all]"
	/tmp/$(PACKAGE)-smoke/bin/python -I -c "import $(PACKAGE) as m; \
		from $(PACKAGE).db import AlembicHelper, NAMING_CONVENTION; \
		from $(PACKAGE).utils import PasswordUtils, JWTUtils, EmailUtils, UploadUtils, is_valid_cpf, is_valid_cnpj, is_valid_phone_br; \
		assert m.__version__, 'no __version__'; \
		assert m.BaseModel and m.BaseRepository and m.AsyncDatabaseManager, 'core primitives missing'; \
		assert AlembicHelper and NAMING_CONVENTION, 'alembic helpers missing'; \
		assert PasswordUtils and JWTUtils and EmailUtils and UploadUtils, 'utils missing'; \
		assert is_valid_cpf and is_valid_cnpj and is_valid_phone_br, 'BR regex helpers missing'; \
		assert not hasattr(m, 'PasswordUtils'), 'root still exports non-core names'; \
		print('Smoke OK · version =', m.__version__)"
	/tmp/$(PACKAGE)-smoke/bin/python -I -c "from $(PACKAGE).ssr import Page, html_response, make_htmx_router, make_web_app_router, build_web_app, detect_build_mode, htmx, aria, data; \
		assert htmx(post='/x') == {'hx-post': '/x'}, 'htmx builder broken'; \
		print('SSR extra OK ·', Page.__name__, html_response.__name__, make_htmx_router.__name__, make_web_app_router.__name__, build_web_app.__name__, detect_build_mode.__name__, htmx.__name__, aria.__name__, data.__name__)"
	/tmp/$(PACKAGE)-smoke/bin/python -I -c "from $(PACKAGE).ui import app_stylesheet; \
		from $(PACKAGE).ui.components import Card, DataTable, NavBar, Pagination; \
		from $(PACKAGE).ui.css import Rule, StyleSheet, ThemeTokens, make_css_router; \
		from $(PACKAGE).ui.forms import form_for, form_stylesheet, parse_form; \
		from $(PACKAGE).ui.layout import Grid, Shell; \
		from $(PACKAGE).ui.pages import Page as UiPage; \
		css = StyleSheet(rules=[Rule('.card', declarations={'padding': '16px'})]).to_css(); \
		assert '.card' in css, 'stylesheet did not render'; \
		print('UI layer OK ·', app_stylesheet.__name__, form_for.__name__, parse_form.__name__, UiPage.__name__)"
	/tmp/$(PACKAGE)-smoke/bin/python -I scripts/smoke_sibling_imports.py
	@rm -rf /tmp/$(PACKAGE)-smoke

version: ## Print the version recorded in pyproject.toml and __init__.py
	@printf "pyproject.toml: "
	@grep -E '^version =' pyproject.toml | head -1
	@printf "__init__.py:    "
	@grep -E "^__version__" $(PACKAGE)/__init__.py | head -1

## ---------- release ----------

tag: ## Tag the current commit with the project version (no push)
	@VER=$$(grep -E '^version =' pyproject.toml | head -1 | sed -E 's/.*"([^"]+)".*/\1/'); \
		git tag "v$$VER" && echo "Tagged v$$VER (run \`git push origin v$$VER\` when ready)"

release: ## Bump versions, run every gate, commit and tag. Usage: make release VERSION=0.2.0 SUBJECT="assunto"
	@test -n "$(VERSION)" || (echo 'Usage: make release VERSION=0.2.0 SUBJECT="assunto"'; exit 1)
	@if [ -n "$$(git status --porcelain)" ]; then \
		echo "Working tree dirty. Commit or stash first."; exit 1; \
	fi
	@grep -q '^## \[$(VERSION)\]' CHANGELOG.md || \
		(echo "CHANGELOG.md has no '## [$(VERSION)]' entry. Write it before releasing."; exit 1)
	@echo "Bumping pyproject.toml and $(PACKAGE)/__init__.py to $(VERSION)"
	sed -i -E 's/^version = "[^"]+"/version = "$(VERSION)"/' pyproject.toml
	sed -i -E 's/^__version__: str = "[^"]+"/__version__: str = "$(VERSION)"/' $(PACKAGE)/__init__.py
# The sed above invalidates uv.lock, which records this package's own
# version. `make check` refreshes it as a side effect -- `uv run` re-locks
# before it runs anything, measured -- but it was never staged, so every
# tagged commit shipped a lock one version behind its pyproject: v0.236.0,
# v0.237.0 and v0.238.0 all drifted. Staging it is the whole fix.
#
# No guard covers this, deliberately: any test asserting the two agree runs
# under `uv run`, which repairs the lock on disk before the test can read
# it, so the guard could never fail. Measured by corrupting the lock and
# watching a bare `uv run python -c pass` put it back.
#
# `make check` here is the only place the suite runs before a tag: `make
# publish` checks, builds and uploads, and does not test
# (tests/test_release_flow_guard.py). When the tree this started from already
# passed `make check`, only the version lines are new, so the guards run and the
# rest is not repeated. scripts/tested_tree.py decides: make expands
# the whole recipe, `$(shell)` included, before it runs the bump.
	@if [ "$(shell uv run python scripts/tested_tree.py passed && echo yes)" = yes ]; then \
		echo "This tree already passed make check: running the short gate."; \
		$(MAKE) lint fmt-check && \
			$(MAKE) -j5 --output-sync=target type test-guards audit docs-build smoke; \
	else \
		$(MAKE) check && $(MAKE) -j3 --output-sync=target audit docs-build smoke; \
	fi
	git add pyproject.toml $(PACKAGE)/__init__.py uv.lock
	@if [ -n "$(SUBJECT)" ]; then \
		git commit -m "feat: v$(VERSION) — $(SUBJECT)"; \
	else \
		echo "No SUBJECT given; using the generic message."; \
		git commit -m "chore: release v$(VERSION)"; \
	fi
	git tag "v$(VERSION)"
	@echo
	@echo "Ready to push. Review with \`git show v$(VERSION)\` then:"
	@echo "    git push origin main"
	@echo "    git push origin v$(VERSION)"
	@echo "    make publish VERSION=$(VERSION)"
	@echo "    make docs-deploy"

# Publishes from this machine what the release workflow published until
# 2026-11-09, when the account was locked for billing and v0.346.0 tagged
# without reaching PyPI. Nothing here depends on GitHub Actions any more.
# Run it from a clean checkout of the pushed tag; every check (HEAD == tag,
# tag x pyproject x __version__ x uv.lock, `uv lock --check`, `make audit`)
# runs before the build, and the upload and the GitHub Release run last.
# The PyPI token (scoped to this project) is typed at the prompt or piped on
# stdin, never exported: the checks run third-party code the lock does not
# bind (pip-audit, the build backend, twine), so the script refuses to start
# with `UV_PUBLISH_TOKEN` in its environment and hands the token to the
# `uv publish` child alone. DRY_RUN=1 runs everything except the upload and
# the GitHub Release, and asks for no token.
publish: ## Check, build, upload to PyPI and create the GitHub Release. Usage: make publish VERSION=0.2.0 [DRY_RUN=1]
	@test -n "$(VERSION)" || (echo 'Usage: make publish VERSION=0.2.0 [DRY_RUN=1]'; exit 1)
	uv run --no-project python scripts/publish.py --version $(VERSION) $(if $(DRY_RUN),--dry-run)

ship: ## Release, push, publish, deploy the docs and verify, in one go. Usage: make ship VERSION=0.2.0 SUBJECT="assunto"
	@test -n "$(VERSION)" -a -n "$(SUBJECT)" || (echo 'Usage: make ship VERSION=0.2.0 SUBJECT="assunto"'; exit 1)
	@uv run --no-project python scripts/ship.py --version "$(VERSION)" --subject "$(SUBJECT)"

## ---------- docs ----------

docs-serve: ## Serve mkdocs with live reload at http://127.0.0.1:8000
	uv run --group docs mkdocs serve

docs-build: ## Build the static docs site into ./site/ (strict — fails on warnings)
	uv run --group docs mkdocs build --strict

docs: docs-build ## Alias for docs-build

# Builds the site once with the `docs-build` build (strict, both locales) and
# pushes that directory to `gh-pages`, which Pages serves as "Deploy from a
# branch". Refuses a dirty tree or a HEAD other than origin/main.
# DRY_RUN=1 builds and checks without pushing.
docs-deploy: ## Build the docs (strict) and push the site to gh-pages. Usage: make docs-deploy [DRY_RUN=1]
	uv run --no-project python scripts/deploy_docs.py $(if $(DRY_RUN),--dry-run)

## ---------- housekeeping ----------

clean: ## Remove caches, build artifacts and coverage data
	rm -rf dist build *.egg-info site
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov
	rm -f .coverage .coverage.*
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
