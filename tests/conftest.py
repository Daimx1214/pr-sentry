"""Shared test helpers: isolated controllers in tmp dirs, fixture loading."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sentry.config import load_config          # noqa: E402
from sentry.controller import Controller        # noqa: E402
from sentry.llm.provider import make_provider   # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]


def make_controller(tmp_path: Path, provider_name: str = "mock", **limit_overrides):
    cfg = load_config(REPO_ROOT)
    cfg.state_file = tmp_path / "state.json"
    cfg.audit_file = tmp_path / "audit.jsonl"
    cfg.stop_file = tmp_path / ".sentry-stop"
    cfg.approvals_dir = tmp_path / "approvals"
    cfg.traces_dir = tmp_path / "traces"
    cfg.provider = provider_name
    for key, value in limit_overrides.items():
        setattr(cfg.limits, key, value)
    return Controller(cfg, make_provider(provider_name), github=None)


def load_fixture(name: str) -> dict:
    return json.loads((REPO_ROOT / "fixtures" / f"{name}.json").read_text())


@pytest.fixture()
def ctl(tmp_path):
    return make_controller(tmp_path)
