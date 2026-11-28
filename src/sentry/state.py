"""Persistent JSON state: idempotency map (F3) + budget counters (F27)."""
from __future__ import annotations

import json
import threading
from pathlib import Path


class State:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self.data: dict = {"runs": {}, "budget": {"run_starts": [], "comments": [], "tokens_by_day": {}}}
        if self.path.exists():
            try:
                self.data.update(json.loads(self.path.read_text(encoding="utf-8")))
            except (json.JSONDecodeError, OSError):
                pass

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
            tmp.replace(self.path)

    # --- idempotency (F3) ---
    @staticmethod
    def key(repo: str, pr: int, sha: str) -> str:
        return f"{repo}#{pr}@{sha}"

    def get_run(self, repo: str, pr: int, sha: str) -> dict | None:
        return self.data["runs"].get(self.key(repo, pr, sha))

    def record_run(self, repo: str, pr: int, sha: str, record: dict) -> None:
        self.data["runs"][self.key(repo, pr, sha)] = record
        self.save()
