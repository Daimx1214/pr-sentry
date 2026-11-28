"""F15 (NICE) — Dependency advisory lookup via Keenable search.

Bounded to a few calls, fully optional: with no KEENABLE_API_KEY in the
environment this returns nothing and never blocks a run.
"""
from __future__ import annotations

import os

import httpx


def lookup_advisories(packages: list[str], max_calls: int = 3) -> list[dict]:
    key = os.environ.get("KEENABLE_API_KEY", "")
    if not key or not packages:
        return []
    out: list[dict] = []
    for pkg in packages[:max_calls]:
        try:
            resp = httpx.post(
                "https://api.keenable.ai/v1/search",
                headers={"Authorization": f"Bearer {key}"},
                json={"query": f"{pkg} security advisory CVE"},
                timeout=15.0,
            )
            if resp.status_code == 200:
                data = resp.json()
                results = data.get("results", [])[:2]
                for r in results:
                    out.append({"package": pkg, "title": r.get("title", ""),
                                "url": r.get("url", "")})
        except Exception:
            continue  # advisory lookup failure never blocks the run (F15)
    return out
