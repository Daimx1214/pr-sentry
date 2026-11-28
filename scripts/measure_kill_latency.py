#!/usr/bin/env python3
"""Measure kill-switch latency: time from STOP-file creation to the moment
a running (sleeping) test process is halted. Published in SAFETY.md.

Run: python3 scripts/measure_kill_latency.py
"""
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sentry.errors import Halted          # noqa: E402
from sentry.safety.killswitch import KillSwitch  # noqa: E402
from sentry.tools import sandbox          # noqa: E402


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="sentry-latency-"))
    ks = KillSwitch(tmp / ".sentry-stop")
    root = sandbox.checkout_files({"tests/__init__.py": "",
                                   "tests/test_ok.py": "def test_ok():\n    assert True\n"})
    outcome = {}

    def run():
        try:
            sandbox.run_tests(root, 'python3 -c "import time; time.sleep(60)"',
                              timeout_s=120, kill=ks)
            outcome["result"] = "completed"
        except Halted:
            outcome["result"] = "halted"
            outcome["at"] = time.monotonic()

    thread = threading.Thread(target=run)
    thread.start()
    time.sleep(1.3)  # deliberately land mid-poll (the runner polls every 500 ms)
    t0 = time.monotonic()
    (tmp / ".sentry-stop").write_text("latency measurement\n")
    thread.join(timeout=20)
    sandbox.cleanup(root)
    if outcome.get("result") != "halted":
        print("FAIL: the sleeping tool was not halted")
        return 1
    latency = outcome["at"] - t0
    print(f"kill-switch latency (STOP file -> sleeping subprocess halted): "
          f"{latency:.2f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
