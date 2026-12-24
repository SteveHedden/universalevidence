# Fast local checks. Run `make check` before pushing. Needs uv (or python3.11) and npm.
VENV   := .venv
PY     := $(VENV)/bin/python
RUFF   ?= uvx ruff@0.15.2
STAMP  := $(VENV)/.installed

.PHONY: check check-data lint test-py test-site
check: lint test-py test-site

# Python env pinned to the production lock (plus pytest), matching the Dockerfile's 3.11.
$(STAMP): requirements-production.lock
	uv venv --python 3.11 --allow-existing $(VENV)
	uv pip install --python $(PY) -r requirements-production.lock "pytest>=8,<10"
	touch $(STAMP)

# Rules and scope live in ruff.toml (deliberately minimal; no autofix, no format).
lint:
	$(RUFF) check .

test-py: $(STAMP)
	$(PY) -m pytest -p no:cacheprovider -q

# Also runs the tests that need data files kept outside the repository. Not part of `check`:
# its result depends on which copy of those files is present.
check-data: $(STAMP)
	UE_TEST_DATA=1 $(PY) -m pytest -p no:cacheprovider -q

# Typecheck plus unit tests; `npm run build` is excluded (slow, rewrites generated files).
# One site test runs a Python fixture, so the pinned environment goes first on the path.
test-site: $(STAMP)
	cd site && npm ci --no-audit --no-fund --prefer-offline && npx tsc --noEmit && \
		PATH="$(CURDIR)/$(VENV)/bin:$$PATH" npm run test:run
