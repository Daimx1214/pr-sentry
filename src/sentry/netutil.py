"""Network environment hygiene.

Some environments ship NO_PROXY entries with bracketed IPv6 hosts
(e.g. "[::1]"), which crash httpx's proxy parser with
`InvalidURL: Invalid port: ':1]'` on the first request. Stripping the
brackets keeps the same bypass semantics and lets httpx work.
Called before any httpx client is built.
"""
from __future__ import annotations

import os

_DONE = False


def sanitize_proxy_env() -> None:
    global _DONE
    if _DONE:
        return
    _DONE = True
    for key in ("NO_PROXY", "no_proxy"):
        value = os.environ.get(key)
        if value:
            fixed = ",".join(e for e in value.split(",") if not e.startswith("["))
            if fixed != value:
                os.environ[key] = fixed
