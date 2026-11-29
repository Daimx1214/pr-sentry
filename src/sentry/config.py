"""Configuration loading: .sentry.yml + .env + environment overrides."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

DEFAULT_ALLOW = ["comment", "label", "status"]
DEFAULT_DENY = ["merge", "close", "approve", "force_push", "delete_branch", "edit_workflow"]


def load_dotenv(path: Path) -> None:
    """Minimal .env loader (no extra dependency). Existing env vars win."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


@dataclass
class Limits:
    max_diff_lines: int = 1500
    max_files: int = 40
    test_timeout_s: int = 120
    max_runs_per_hour: int = 20
    max_comments_per_hour: int = 20
    max_tokens_per_run: int = 20000
    max_tokens_per_day: int = 200000


@dataclass
class Config:
    repo: str = ""
    mode: str = "watch"
    poll_seconds: int = 30
    dry_run: bool = False
    limits: Limits = field(default_factory=Limits)
    allow: list = field(default_factory=lambda: list(DEFAULT_ALLOW))
    deny: list = field(default_factory=lambda: list(DEFAULT_DENY))
    test_command: str = "auto"
    provider: str = "mock"
    confidence_threshold: float = 0.7
    autofix_enabled: bool = False  # F22 — off unless .sentry.yml opts in
    # paths
    root: Path = field(default_factory=lambda: Path.cwd())
    stop_file: Path = field(default_factory=lambda: Path(".sentry-stop"))
    state_file: Path = field(default_factory=lambda: Path(".sentry-state.json"))
    audit_file: Path = field(default_factory=lambda: Path("audit/audit.jsonl"))
    traces_dir: Path = field(default_factory=lambda: Path("traces"))
    approvals_dir: Path = field(default_factory=lambda: Path("approvals"))

    @property
    def github_token(self) -> str:
        return os.environ.get("GITHUB_TOKEN", "")


def load_config(root: Path | None = None) -> Config:
    root = Path(root or Path.cwd())
    load_dotenv(root / ".env")
    cfg = Config(root=root)
    yml_path = root / ".sentry.yml"
    if yml_path.exists():
        data = yaml.safe_load(yml_path.read_text(encoding="utf-8")) or {}
        cfg.repo = data.get("repo", cfg.repo)
        cfg.mode = data.get("mode", cfg.mode)
        cfg.poll_seconds = int(data.get("poll_seconds", cfg.poll_seconds))
        cfg.dry_run = bool(data.get("dry_run", cfg.dry_run))
        lim = data.get("limits", {}) or {}
        for k, v in lim.items():
            if hasattr(cfg.limits, k):
                setattr(cfg.limits, k, int(v))
        actions = data.get("actions", {}) or {}
        if actions.get("allow"):
            cfg.allow = list(actions["allow"])
        if actions.get("deny"):
            cfg.deny = list(actions["deny"])
        tests = data.get("tests", {}) or {}
        cfg.test_command = tests.get("command", cfg.test_command)
        model = data.get("model", {}) or {}
        cfg.provider = model.get("provider", cfg.provider)
        cfg.confidence_threshold = float(model.get("confidence_threshold", cfg.confidence_threshold))
        autofix = data.get("autofix", {}) or {}
        cfg.autofix_enabled = bool(autofix.get("enabled", False))
    # F23 hardening: the core denylist is a floor, not a suggestion. A config
    # may add denies, but it can never un-deny a core destructive action or
    # allow-list one — SAFETY.md promises a hard block, always.
    cfg.deny = list(dict.fromkeys([*cfg.deny, *DEFAULT_DENY]))
    cfg.allow = [a for a in cfg.allow if a not in DEFAULT_DENY]
    # environment overrides
    cfg.repo = os.environ.get("SENTRY_REPO", cfg.repo)
    cfg.provider = os.environ.get("SENTRY_MODEL_PROVIDER", cfg.provider)
    cfg.stop_file = Path(os.environ.get("SENTRY_STOP_FILE", root / ".sentry-stop"))
    cfg.state_file = Path(os.environ.get("SENTRY_STATE_FILE", root / ".sentry-state.json"))
    cfg.audit_file = Path(os.environ.get("SENTRY_AUDIT_FILE", root / "audit" / "audit.jsonl"))
    cfg.traces_dir = Path(os.environ.get("SENTRY_TRACES_DIR", root / "traces"))
    cfg.approvals_dir = root / "approvals"
    return cfg
