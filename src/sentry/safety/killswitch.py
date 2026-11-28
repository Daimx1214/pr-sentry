"""F24 — Kill switch.

Sources (any one halts the agent):
  * the STOP file (default: ./.sentry-stop, legacy name ./STOP also honoured)
  * the environment flag SENTRY_HALT=1 (or SENTRY_STOP=1)
  * the `sentry stop` CLI command (writes the STOP file)
  * the dashboard kill button (writes the STOP file)
  * SIGINT (the CLI installs a handler that sets the in-process flag)

Checked before EVERY tool call (in the gate), between every pipeline step,
and inside long waits — the test runner polls it every 500 ms.
The agent never removes the STOP file itself; only `sentry reset` does.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from ..errors import Halted


class KillSwitch:
    def __init__(self, stop_file: Path):
        self.stop_file = Path(stop_file)
        self._flag = False
        self._source: str | None = None

    # -- triggers ---------------------------------------------------------
    def trip(self, source: str = "signal") -> None:
        self._flag = True
        self._source = source

    def triggered_source(self) -> str | None:
        if os.environ.get("SENTRY_HALT") == "1" or os.environ.get("SENTRY_STOP") == "1":
            return "env flag"
        for candidate in (self.stop_file, Path("STOP")):
            try:
                if candidate.exists():
                    return f"STOP file ({candidate})"
            except OSError:
                continue
        if self._flag:
            return self._source or "signal"
        return None

    def is_triggered(self) -> bool:
        return self.triggered_source() is not None

    # -- enforcement ------------------------------------------------------
    def check(self) -> None:
        source = self.triggered_source()
        if source is not None:
            raise Halted(source)

    def wait(self, seconds: float, poll: float = 0.1) -> bool:
        """Sleep up to `seconds`, checking the switch. True if halted mid-wait."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.is_triggered():
                return True
            time.sleep(min(poll, max(0.0, deadline - time.monotonic())))
        return self.is_triggered()
