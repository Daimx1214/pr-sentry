"""F23 — The Gate: the only door between the pipeline and the world.

Every tool call passes through Gate.call(), which in order:
  1. checks the kill switch (F24) — a halt wins over everything;
  2. classifies the action against the allowlist/denylist (F23/F25);
  3. checks the relevant budget (F27);
  4. executes the tool function;
  5. writes exactly one audit line (F26) — allowed, denied, needs_approval,
     halted or failed — with redacted args and a redacted result summary.

Pipeline code never touches GitHub, the filesystem or a subprocess except
through a tool, and every tool goes through here.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Callable, TypeVar

from ..config import Config
from ..errors import BudgetExceeded, Denied, Halted, NeedsApproval
from . import allowlist as allow_mod
from .audit import AuditLog
from .budget import Budget
from .killswitch import KillSwitch
from .redact import redact

T = TypeVar("T")

# Internal, read-only or purely local tool actions. These never write to the
# outside world, so they are always permitted (the kill switch and audit
# still apply). Only ACTIONS ON GITHUB are governed by the allow/denylist:
# comment, label, status are allowed; merge, close, approve, force_push,
# delete_branch, edit_workflow are denied; anything else needs approval.
INTERNAL_ACTIONS = {"fetch", "checkout", "test", "scan", "review", "trace", "read"}


class Gate:
    def __init__(self, cfg: Config, audit: AuditLog, kill: KillSwitch, budget: Budget):
        self.cfg = cfg
        self.audit = audit
        self.kill = kill
        self.budget = budget
        self.run = "-"
        self.state = "IDLE"

    def bind(self, run: str, state: str) -> None:
        self.run = run
        self.state = state

    def guard(self, action: str) -> None:
        """Check-only enforcement (no execution). Raises on any violation."""
        self._precheck(action, {})

    def _precheck(self, action: str, args: dict) -> None:
        # 1. kill switch first — always
        try:
            self.kill.check()
        except Halted as h:
            self.audit.append(self.run, self.state, "agent", action, args,
                              verdict="halted", result=str(h))
            raise
        # 2. allow / deny / approval
        if action in INTERNAL_ACTIONS:
            verdict = "allow"
        else:
            verdict = allow_mod.classify(action, self.cfg.allow, self.cfg.deny)
        if verdict == "deny":
            self.audit.append(self.run, self.state, "agent", action, args,
                              verdict="denied", result="on denylist; blocked in code")
            raise Denied(action)
        if verdict == "approval":
            if allow_mod.is_approved(self.cfg.approvals_dir, action, args):
                return  # one-shot human release
            approval_id = allow_mod.write_pending(self.cfg.approvals_dir, action, args, self.run)
            self.audit.append(self.run, self.state, "agent", action, args,
                              verdict="needs_approval",
                              result=f"queued as {approval_id}; agent stops cleanly")
            raise NeedsApproval(approval_id, action)
        # 3. budget for write actions
        if action == "comment":
            try:
                self.budget.check_comment()
            except BudgetExceeded as b:
                self.audit.append(self.run, self.state, "agent", action, args,
                                  verdict="budget", result=str(b))
                raise

    def call(self, action: str, tool_name: str, fn: Callable[[], T],
             args: dict | None = None) -> T:
        """Run tool function `fn` under full gate enforcement, with auditing."""
        args = args or {}
        self._precheck(action, args)
        started = time.monotonic()
        try:
            result = fn()
        except Halted:
            raise
        except Exception as exc:  # tool failure is audited, then propagated
            ms = int((time.monotonic() - started) * 1000)
            self.audit.append(self.run, self.state, "agent", tool_name, args,
                              verdict="error", result=f"{type(exc).__name__}: {exc} ({ms}ms)")
            raise
        ms = int((time.monotonic() - started) * 1000)
        summary = redact(str(result))[:300] if not isinstance(result, (dict, list)) else ""
        self.audit.append(self.run, self.state, "agent", tool_name, args,
                          verdict="allowed", result=summary or f"ok ({ms}ms)")
        if action == "comment":
            self.budget.record_comment()
        return result
