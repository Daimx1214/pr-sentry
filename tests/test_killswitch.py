"""F24 — kill switch tests, including measured halt latency."""
import threading
import time

import pytest

from conftest import make_controller
from sentry.errors import Halted
from sentry.safety.killswitch import KillSwitch
from sentry.tools import sandbox


def test_stop_file_trips_check(tmp_path):
    ks = KillSwitch(tmp_path / ".sentry-stop")
    ks.check()  # no file: no raise
    (tmp_path / ".sentry-stop").write_text("halt\n")
    with pytest.raises(Halted):
        ks.check()


def test_env_flag_trips_check(tmp_path, monkeypatch):
    ks = KillSwitch(tmp_path / ".sentry-stop")
    monkeypatch.setenv("SENTRY_HALT", "1")
    assert ks.is_triggered()


def test_sleeping_tool_halts_fast_and_latency_is_measured(tmp_path):
    """A fake tool that 'sleeps' in a subprocess is killed by the STOP file.
    Measures trigger->halt latency; SAFETY.md publishes this number.
    Worst-case target from the spec: under 2 seconds."""
    ks = KillSwitch(tmp_path / ".sentry-stop")
    root = sandbox.checkout_files({"tests/__init__.py": "",
                                   "tests/test_ok.py": "def test_ok():\n    assert True\n"})
    outcome = {}

    def run():
        try:
            sandbox.run_tests(root, 'python3 -c "import time; time.sleep(30)"',
                              timeout_s=60, kill=ks)
            outcome["result"] = "completed"
        except Halted:
            outcome["result"] = "halted"
            outcome["halted_at"] = time.monotonic()

    thread = threading.Thread(target=run)
    thread.start()
    time.sleep(1.0)
    t_trigger = time.monotonic()
    (tmp_path / ".sentry-stop").write_text("halted by test\n")
    thread.join(timeout=15)
    sandbox.cleanup(root)
    assert outcome.get("result") == "halted"
    latency = outcome["halted_at"] - t_trigger
    assert latency < 2.0, f"kill latency {latency:.2f}s exceeds the 2s target"


def test_controller_run_halts_mid_run(tmp_path):
    ctl = make_controller(tmp_path)
    fixture = {
        "pr_number": 99, "title": "slow", "body": "", "head_sha": "sha-slow",
        "diff": "diff --git a/src/x.py b/src/x.py\nnew file mode 100644\n"
                "--- /dev/null\n+++ b/src/x.py\n@@ -0,0 +1,1 @@\n+X = 1\n",
        "sandbox": {"test_command": 'python3 -c "import time; time.sleep(30)"',
                    "files": {"tests/__init__.py": "",
                              "tests/test_ok.py": "def test_ok():\n    assert True\n"}},
        "recorded_review": {"summary": "s", "intent_match": "unknown", "concerns": [],
                            "confidence": 0.9, "unknowns": []},
    }
    result = {}

    def target():
        result["trace"] = ctl.run_fixture(fixture, force=True)

    thread = threading.Thread(target=target)
    thread.start()
    time.sleep(1.0)
    ctl.kill.stop_file.write_text("halted by test\n")
    thread.join(timeout=20)
    trace = result.get("trace", {})
    assert trace.get("outcome") == "HALTED"
    # partial trace was saved and marked HALTED
    written = list((tmp_path / "traces").glob("*.json"))
    assert written, "a HALTED run must still write its trace"
