"""F27 — Budget and rate limits.

Max runs/hour, max comments/hour, max tokens per run and per day.
A breach raises BudgetExceeded: the agent halts and the audit log records why.
Counters persist in the state file so limits hold across processes.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from ..config import Limits
from ..errors import BudgetExceeded
from ..state import State

HOUR = 3600


class Budget:
    def __init__(self, limits: Limits, state: State):
        self.limits = limits
        self.state = state

    def _prune(self, key: str) -> list[float]:
        now = time.time()
        kept = [t for t in self.state.data["budget"][key] if now - t < HOUR]
        self.state.data["budget"][key] = kept
        return kept

    def check_run_start(self) -> None:
        if len(self._prune("run_starts")) >= self.limits.max_runs_per_hour:
            raise BudgetExceeded(f"max_runs_per_hour={self.limits.max_runs_per_hour} reached")

    def record_run_start(self) -> None:
        self.state.data["budget"]["run_starts"].append(time.time())
        self.state.save()

    def check_comment(self) -> None:
        if len(self._prune("comments")) >= self.limits.max_comments_per_hour:
            raise BudgetExceeded(f"max_comments_per_hour={self.limits.max_comments_per_hour} reached")

    def record_comment(self) -> None:
        self.state.data["budget"]["comments"].append(time.time())
        self.state.save()

    def check_tokens(self, run_tokens: int, adding: int = 0) -> None:
        if run_tokens + adding > self.limits.max_tokens_per_run:
            raise BudgetExceeded(
                f"max_tokens_per_run={self.limits.max_tokens_per_run} would be exceeded "
                f"({run_tokens}+{adding})"
            )
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        used_today = self.state.data["budget"]["tokens_by_day"].get(day, 0)
        if used_today + adding > self.limits.max_tokens_per_day:
            raise BudgetExceeded(f"max_tokens_per_day={self.limits.max_tokens_per_day} reached")

    def record_tokens(self, n: int) -> None:
        if n <= 0:
            return
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        by_day = self.state.data["budget"]["tokens_by_day"]
        by_day[day] = by_day.get(day, 0) + n
        self.state.save()

    def meters(self) -> dict:
        runs = len(self._prune("run_starts"))
        comments = len(self._prune("comments"))
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return {
            "runs_last_hour": runs,
            "max_runs_per_hour": self.limits.max_runs_per_hour,
            "comments_last_hour": comments,
            "max_comments_per_hour": self.limits.max_comments_per_hour,
            "tokens_today": self.state.data["budget"]["tokens_by_day"].get(day, 0),
            "max_tokens_per_day": self.limits.max_tokens_per_day,
        }
