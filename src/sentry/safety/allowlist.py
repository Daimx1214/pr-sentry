"""F23/F25 — Allowlist, denylist, and the approval queue.

classify(action) -> "allow" | "deny" | "approval"
  * deny-listed actions are hard-blocked forever (merge, force-push, ...).
  * allow-listed actions run.
  * anything else is NOT executed: it is written to approvals/ as a pending
    item and the agent stops cleanly (F25). `sentry approve <id>` releases it.
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path


def classify(action: str, allow: list[str], deny: list[str]) -> str:
    if action in deny:
        return "deny"
    if action in ALLOWLIST_ONLY:
        # F22: autofix_push may ONLY ever run when a human has explicitly
        # allow-listed it in the repo config. It is never released through
        # the approval queue — an operator approving a queued item must not
        # be able to turn on branch pushes by accident.
        return "allow" if action in allow else "deny"
    if action in allow:
        return "allow"
    return "approval"


# Actions that are denied unless explicitly present in the config allowlist.
ALLOWLIST_ONLY = {"autofix_push"}


def write_pending(approvals_dir: Path, action: str, args: dict, run: str) -> str:
    approvals_dir.mkdir(parents=True, exist_ok=True)
    # The id must be unique per queued item: a second-resolution timestamp
    # alone lets two calls in the same second collide, and the newer pending
    # record would silently overwrite an already-approved one.
    approval_id = f"a_{int(time.time())}_{action}_{uuid.uuid4().hex[:8]}"
    record = {
        "id": approval_id,
        "action": action,
        "args": args,
        "run": run,
        "status": "pending",
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    (approvals_dir / f"{approval_id}.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    return approval_id


def list_pending(approvals_dir: Path) -> list[dict]:
    out = []
    if approvals_dir.exists():
        for f in sorted(approvals_dir.glob("*.json")):
            try:
                rec = json.loads(f.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if rec.get("status") == "pending":
                out.append(rec)
    return out


def approve(approvals_dir: Path, approval_id: str) -> bool:
    f = approvals_dir / f"{approval_id}.json"
    if not f.exists():
        return False
    rec = json.loads(f.read_text(encoding="utf-8"))
    rec["status"] = "approved"
    f.write_text(json.dumps(rec, indent=1), encoding="utf-8")
    return True


def _normalised(args: dict | None) -> str:
    return json.dumps(args or {}, sort_keys=True, default=str)


def is_approved(approvals_dir: Path, action: str, args: dict | None = None) -> bool:
    """True if a human approved this exact call (one-shot release).

    The release is bound to the queued record's args: approving one queued
    call must never silently release a *different* call of the same action.
    """
    if not approvals_dir.exists():
        return False
    for f in sorted(approvals_dir.glob("*.json")):
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if rec.get("action") == action and rec.get("status") == "approved":
            if args is not None and _normalised(rec.get("args")) != _normalised(args):
                continue
            rec["status"] = "consumed"
            f.write_text(json.dumps(rec, indent=1), encoding="utf-8")
            return True
    return False
