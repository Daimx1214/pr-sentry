PY ?= python3
export PYTHONPATH := src:$(shell $(PY) -c "import site; print(site.getusersitepackages())" 2>/dev/null)

.PHONY: setup demo test watch trappack doctor

setup:
	$(PY) -m pip install --user --break-system-packages -q httpx "pydantic>=2" pyyaml fastapi uvicorn pytest
	@echo "setup done. Try: make demo"

demo:
	$(PY) -m sentry.cli demo

test:
	$(PY) -m pytest -q

watch:
	$(PY) -m sentry.cli watch

trappack:
	$(PY) -m sentry.cli trappack trappack

doctor:
	$(PY) -m sentry.cli doctor
