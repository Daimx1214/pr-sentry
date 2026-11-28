"""F22 — Push whitespace-only fixes onto a PR's own head branch.

Used only when the feature is enabled in config AND the Gate has allowed
the `autofix_push` action (explicit allowlist entry — see allowlist.py).

Safety properties:
  * operates on the configured repo only, on the PR's own head branch;
  * verifies the branch head still equals the SHA the run reviewed —
    a moved SHA aborts the push (never races another writer);
  * never force-pushes;
  * the token is passed through a temporary GIT_ASKPASS script and the
    process environment — never in argv, never in the clone URL, never
    logged;
  * commits as "PR Sentry <pr-sentry@localhost>" with the fixed message
    "PR Sentry auto-fix: whitespace only".
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from ..analysis.autofix import fix_content, is_text_file

COMMIT_MESSAGE = "PR Sentry auto-fix: whitespace only"


class AutofixError(Exception):
    pass


def _git(args: list[str], cwd: Path, env: dict, timeout: int = 120) -> str:
    proc = subprocess.run(["git", *args], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise AutofixError(f"git {' '.join(args[:2])} failed: "
                           f"{(proc.stderr or proc.stdout).strip()[:300]}")
    return proc.stdout.strip()


def push_autofix(repo: str, branch: str, expected_head_sha: str,
                 changed_paths: list[str], token: str) -> dict:
    """Clone `branch` of `repo`, whitespace-fix `changed_paths`, commit and
    push. Returns {"commit": sha, "files": [...], "fixes": {...}}.
    Raises AutofixError on any failure (caller records and continues)."""
    if not token:
        raise AutofixError("no GitHub token available for the autofix push")
    if not branch or branch.startswith("-"):
        raise AutofixError(f"unsafe branch name: {branch!r}")
    targets = [p for p in changed_paths if is_text_file(p)]
    if not targets:
        raise AutofixError("no changed text files to fix")

    with tempfile.TemporaryDirectory(prefix="prsentry-autofix-") as td:
        tmp = Path(td)
        askpass = tmp / "askpass.sh"
        askpass.write_text(
            "#!/bin/sh\n"
            "case \"$1\" in\n"
            "  *Username*) echo \"x-access-token\" ;;\n"
            "  *) echo \"$PRSENTRY_GIT_TOKEN\" ;;\n"
            "esac\n", encoding="utf-8")
        askpass.chmod(0o700)
        env = dict(os.environ)
        env.update({
            "HOME": str(tmp),
            "GIT_ASKPASS": str(askpass),
            "GIT_TERMINAL_PROMPT": "0",
            "PRSENTRY_GIT_TOKEN": token,
        })
        work = tmp / "repo"
        _git(["clone", "--quiet", "--branch", branch, "--single-branch",
              f"https://github.com/{repo}.git", str(work)], tmp, env)
        head = _git(["rev-parse", "HEAD"], work, env)
        if head != expected_head_sha:
            raise AutofixError(
                f"head moved: expected {expected_head_sha[:12]}, "
                f"branch is at {head[:12]} — aborting autofix")
        touched: list[str] = []
        totals = {"crlf_lines": 0, "trailing_ws_lines": 0, "final_newline_added": 0}
        for rel in targets:
            path = work / rel
            if not path.is_file():
                continue
            original = path.read_bytes().decode("utf-8", errors="strict")
            fixed, counts = fix_content(original)
            if fixed != original:
                path.write_bytes(fixed.encode("utf-8"))
                touched.append(rel)
                totals["crlf_lines"] += counts["crlf_lines"]
                totals["trailing_ws_lines"] += counts["trailing_ws_lines"]
                totals["final_newline_added"] += int(counts["final_newline_added"])
        if not touched:
            raise AutofixError("no file content changed after fixing "
                               "(detection/push mismatch)")
        _git(["add", "--", *touched], work, env)
        _git(["-c", "user.name=PR Sentry", "-c", "user.email=pr-sentry@localhost",
              "commit", "--quiet", "-m", COMMIT_MESSAGE], work, env)
        new_head = _git(["rev-parse", "HEAD"], work, env)
        _git(["push", "origin", f"HEAD:{branch}"], work, env)
        return {"commit": new_head, "files": touched, "fixes": totals}
