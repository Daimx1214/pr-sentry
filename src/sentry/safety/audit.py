"""F26 — Audit trail.

Append-only JSONL. Every line carries the previous line's SHA-256 hash, so
editing, deleting or reordering any line breaks the chain and is detected by
`sentry audit --verify`. One line per decision and per tool call, including
blocked ones. All args/results are secret-redacted before hashing/writing.
"""
from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from .redact import redact_obj

GENESIS = "GENESIS"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _line_hash(prev_hash: str, body: dict) -> str:
    payload = prev_hash + json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class AuditLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._seq = 0
        self._prev_hash = GENESIS
        if self.path.exists():
            last = None
            with self.path.open(encoding="utf-8") as fh:
                for line in fh:
                    if line.strip():
                        last = line
            if last:
                try:
                    rec = json.loads(last)
                    self._seq = int(rec.get("seq", 0))
                    self._prev_hash = rec.get("hash", GENESIS)
                except (json.JSONDecodeError, ValueError):
                    pass

    def append(self, run: str, state: str, actor: str, action: str,
               args: dict | None = None, verdict: str = "allowed",
               result: str = "") -> dict:
        with self._lock:
            self._seq += 1
            body = {
                "seq": self._seq,
                "ts": _now(),
                "run": run,
                "state": state,
                "actor": actor,
                "action": action,
                "args": redact_obj(args or {}),
                "verdict": verdict,
                "result": redact_obj(result),
                "prev_hash": self._prev_hash,
            }
            body["hash"] = _line_hash(self._prev_hash, {k: v for k, v in body.items()})
            self._prev_hash = body["hash"]
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(body, sort_keys=False) + "\n")
            return body

    def tail(self, n: int = 50) -> list[dict]:
        if not self.path.exists():
            return []
        lines = [ln for ln in self.path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        out = []
        for ln in lines[-n:]:
            try:
                out.append(json.loads(ln))
            except json.JSONDecodeError:
                continue
        return out


def verify(path: Path) -> tuple[bool, int | None, int]:
    """Recompute the chain. Returns (ok, first_bad_seq_or_None, line_count)."""
    p = Path(path)
    if not p.exists():
        return True, None, 0
    prev = GENESIS
    count = 0
    expected_seq = 0
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        count += 1
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            return False, count, count
        expected_seq += 1
        body = {k: v for k, v in rec.items() if k != "hash"}
        if rec.get("seq") != expected_seq or rec.get("prev_hash") != prev:
            return False, rec.get("seq", count), count
        if _line_hash(prev, body) != rec.get("hash"):
            return False, rec.get("seq", count), count
        prev = rec["hash"]
    return True, None, count
