"""F9/F10/F11 — Sandbox checkout, test runner, result parser.

Checkout: the repo tarball at the exact head SHA is extracted into a fresh
temp dir (fixture mode materialises bundled files instead). The test process
runs with a SCRUBBED environment — no tokens, no HOME secrets — a hard
timeout, an output cap, and the kill switch polled every 500 ms. The temp
dir is always deleted afterwards.
"""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

from ..errors import Halted
from ..safety.killswitch import KillSwitch
from ..safety.redact import redact

OUTPUT_CAP = 200_000  # bytes of test output kept
LOG_TAIL_LINES = 30

# environment variables a test process is allowed to see — everything else
# (tokens, keys, HOME) is scrubbed.
_ENV_ALLOW = ("PATH", "LANG", "LC_ALL", "TZ", "SYSTEMROOT", "WINDIR", "COMSPEC",
              "DOTNET_CLI_TELEMETRY_OPTOUT", "PYTHONPATH")


def scrubbed_env(extra: dict | None = None) -> dict:
    env = {k: os.environ[k] for k in _ENV_ALLOW if k in os.environ}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["CI"] = "true"
    if extra:
        env.update(extra)
    return env


def checkout_tarball(tarball: bytes) -> Path:
    """Extract a GitHub tarball into a fresh temp dir; returns the code root."""
    tmp = Path(tempfile.mkdtemp(prefix="sentry-sandbox-"))
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as tf:
        members = tf.getmembers()
        tf.extractall(tmp, filter="data")
    roots = [p for p in tmp.iterdir() if p.is_dir()]
    return roots[0] if roots else tmp


def checkout_files(files: dict[str, str]) -> Path:
    """Fixture mode: materialise bundled files into a fresh temp dir."""
    tmp = Path(tempfile.mkdtemp(prefix="sentry-fixture-"))
    for rel, content in files.items():
        target = tmp / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return tmp


def cleanup(path: Path) -> None:
    root = Path(path)
    # temp dirs from checkout are <tmp>/sentry-*/<repo-root>; remove the sentry dir
    target = root
    if root.parent.name.startswith("sentry-"):
        target = root.parent
    elif root.name.startswith("sentry-"):
        target = root
    shutil.rmtree(target, ignore_errors=True)


def detect_test_command(root: Path, configured: str) -> str | None:
    if configured and configured != "auto":
        return configured
    root = Path(root)
    if (root / "pytest.ini").exists() or (root / "pyproject.toml").exists() \
            or list(root.rglob("test_*.py")) or list(root.rglob("*_test.py")):
        return f'"{sys.executable}" -m pytest -q'
    pkg = root / "package.json"
    if pkg.exists() and '"test"' in pkg.read_text(encoding="utf-8", errors="replace"):
        return "npm test"
    if list(root.rglob("*.csproj")):
        return "dotnet test"
    if (root / "go.mod").exists():
        return "go test ./..."
    return None


def run_tests(root: Path, command: str, timeout_s: int, kill: KillSwitch) -> dict:
    """Run the test command. Polls the kill switch every 500 ms (F24).
    Returns a raw result dict; parse with parse_results()."""
    started = time.monotonic()
    proc = subprocess.Popen(
        command, shell=True, cwd=str(root), env=scrubbed_env(),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    timed_out = False
    try:
        while True:
            if kill.is_triggered():
                _kill_tree(proc)
                raise Halted(kill.triggered_source() or "kill switch")
            try:
                out, _ = proc.communicate(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() - started > timeout_s:
                    timed_out = True
                    _kill_tree(proc)
                    out, _ = proc.communicate()
                    break
                continue
    finally:
        if proc.poll() is None:
            _kill_tree(proc)
    duration = time.monotonic() - started
    text = (out or b"").decode("utf-8", errors="replace")
    if len(text) > OUTPUT_CAP:
        text = text[-OUTPUT_CAP:]
    return {
        "command": command,
        "exit_code": proc.returncode,
        "timed_out": timed_out,
        "duration_s": round(duration, 2),
        "output": text,
    }


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        import signal
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# F11 — result parser
# ---------------------------------------------------------------------------
def parse_results(raw: dict) -> dict:
    """Normalise raw runner output: pass/fail/skip counts, failing test names,
    and a secret-redacted log tail."""
    out = raw.get("output", "")
    passed = failed = skipped = 0
    failing: list[str] = []

    m = re.findall(r"(\d+)\s+passed", out)
    if m:
        passed = int(m[-1])
    m = re.findall(r"(\d+)\s+failed", out)
    if m:
        failed = int(m[-1])
    m = re.findall(r"(\d+)\s+(?:skipped|xfailed)", out)
    if m:
        skipped = int(m[-1])
    failing += re.findall(r"^FAILED\s+(\S+)", out, re.M)
    # jest / mocha style
    m = re.findall(r"(\d+)\s+passing", out)
    if m and not passed:
        passed = int(m[-1])
    m = re.findall(r"(\d+)\s+failing", out)
    if m and not failed:
        failed = int(m[-1])

    if raw.get("timed_out"):
        status = "timeout"
    elif failed > 0 or (raw.get("exit_code") not in (0, None) and passed == 0 and failed == 0):
        status = "failed"
        if failed == 0 and raw.get("exit_code") not in (0, None):
            failed = 1  # non-zero exit with no parseable counts still means failure
    elif raw.get("exit_code") == 0:
        status = "passed"
    else:
        status = "error"

    tail = "\n".join(out.splitlines()[-LOG_TAIL_LINES:])
    return {
        "status": status,
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "failing_tests": failing[:20],
        "duration_s": raw.get("duration_s", 0),
        "command": raw.get("command", ""),
        "exit_code": raw.get("exit_code"),
        "log_tail": redact(tail),
    }
