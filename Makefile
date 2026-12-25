.PHONY: setup test lint js-check demo-check line-check check demo ui doctor build-demo clean

VENV := .venv
PYTHON := $(VENV)/bin/python
PIP := $(VENV)/bin/pip
RUFF := $(VENV)/bin/ruff
PYTEST := $(VENV)/bin/pytest

setup:
	python3 -m venv $(VENV)
	$(PIP) install --upgrade pip
	$(PIP) install -e ".[dev]"

test:
	$(PYTEST) -q

lint:
	$(RUFF) check src tests scripts

line-check:
	@$(PYTHON) -c '\
import pathlib, sys; \
bad = []; \
exts = {".py", ".sql", ".js", ".css"}; \
roots = [pathlib.Path("src"), pathlib.Path("snowflake"), pathlib.Path("tests"), pathlib.Path("scripts")]; \
files = [p for r in roots if r.exists() for p in r.rglob("*") if p.is_file() and p.suffix in exts]; \
[bad.append((p, len(p.read_text(encoding="utf-8").splitlines()))) for p in sorted(files) if len(p.read_text(encoding="utf-8").splitlines()) >= 400]; \
print(f"Checked {len(files)} files for <400 line limit."); \
[print(f"FAIL: {p} has {n} lines (>=400)") for p, n in bad]; \
sys.exit(1 if bad else 0)'

check: lint line-check js-check demo-check test

js-check:
	@for f in src/container_tracker/render/*.js; do \
		node --check "$$f"; \
	done

demo-check:
	@$(PYTHON) -c '\
import pathlib, sys; \
html = pathlib.Path("docs/index.html").read_text(encoding="utf-8"); \
assert "<meta name=\"theme-color\"" in html, "docs/index.html missing theme-color meta"; \
assert "viewport-fit=cover" in html, "docs/index.html missing viewport-fit=cover"; \
print("Verified docs/index.html mobile head & offline invariants.")'

demo:
	$(PYTHON) -m container_tracker demo

ui:
	$(PYTHON) -m container_tracker ui

doctor:
	$(PYTHON) -m container_tracker doctor

build-demo:
	$(PYTHON) scripts/build_demo.py

clean:
	rm -rf output/ .pytest_cache/ .ruff_cache/ build/ dist/ src/*.egg-info
