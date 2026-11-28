"""F15 (NICE) — Dependency advisory lookup via Keenable search.

Bounded (max 3 lookups per run), fully optional, and it NEVER blocks or
fails a run: with no KEENABLE_API_KEY in the environment it skips
gracefully, and any HTTP error or timeout is swallowed and recorded by
the caller in the run trace.
"""
from __future__ import annotations

import os
import re

import httpx

from ..netutil import sanitize_proxy_env

MAX_CALLS = 3
SEARCH_URL = "https://api.keenable.ai/v1/search"

# The scanner's R5 notes embed the package name in a few fixed shapes.
_PKG_PATTERNS = [
    re.compile(r"new dependency:\s*(\S+)"),
    re.compile(r"major version bump:\s*(\S+)"),
    re.compile(r"dependency version change:\s*(\S+)"),
    re.compile(r"dependency added/changed in package\.json:\s*(\S+)"),
]


def package_name(finding: dict) -> str | None:
    """Extract the changed package name from an R5 finding dict, if any."""
    if finding.get("rule") != "R5":
        return None
    note = finding.get("note", "")
    for pattern in _PKG_PATTERNS:
        m = pattern.search(note)
        if m:
            return m.group(1).strip().lower()
    return None


def packages_from_findings(findings: list[dict],
                           max_packages: int = MAX_CALLS) -> list[str]:
    """Changed package names from R5 findings, deduped, order preserved."""
    out: list[str] = []
    for f in findings:
        name = package_name(f)
        if name and name not in out:
            out.append(name)
        if len(out) >= max_packages:
            break
    return out


def _search_one(key: str, pkg: str) -> list[dict]:
    sanitize_proxy_env()  # same proxy-env guard as the GitHub/LLM clients
    resp = httpx.post(
        SEARCH_URL,
        headers={"Authorization": f"Bearer {key}"},
        json={"query": f"{pkg} security advisory CVE"},
        timeout=15.0,
    )
    resp.raise_for_status()
    data = resp.json()
    results = data.get("results", [])[:2]
    return [{"package": pkg, "title": r.get("title", ""),
             "url": r.get("url", "")} for r in results]


def lookup_advisories(packages: list[str], max_calls: int = MAX_CALLS) -> list[dict]:
    """Low-level lookup. Returns [] with no key; per-package errors skipped."""
    key = os.environ.get("KEENABLE_API_KEY", "")
    if not key or not packages:
        return []
    out: list[dict] = []
    for pkg in packages[:max_calls]:
        try:
            out.extend(_search_one(key, pkg))
        except Exception:
            continue  # advisory lookup failure never blocks the run (F15)
    return out


def collect_advisories(findings: list[dict], max_calls: int = MAX_CALLS) -> dict:
    """High-level F15 step for the controller. NEVER raises.

    Returns {"status": <human line for the trace>, "notes": [...],
    "packages": [...]}. The status distinguishes the three honest cases:
    no key (skipped), lookup ran (ok / nothing found), lookup failed.
    """
    packages = packages_from_findings(findings, max_calls)
    if not packages:
        return {"status": "keenable: no dependency packages identified",
                "notes": [], "packages": []}
    key = os.environ.get("KEENABLE_API_KEY", "")
    if not key:
        return {"status": "keenable: skipped (no API key)",
                "notes": [], "packages": packages}
    notes: list[dict] = []
    errors: list[str] = []
    for pkg in packages[:max_calls]:
        try:
            notes.extend(_search_one(key, pkg))
        except Exception as exc:  # swallowed — recorded, never fatal
            errors.append(f"{pkg}: {type(exc).__name__}")
    if errors and not notes:
        return {"status": f"keenable: error ({'; '.join(errors)}) — run continues",
                "notes": [], "packages": packages}
    status = f"keenable: ok ({len(notes)} advisory note(s) for {len(packages)} package(s))"
    if errors:
        status += f"; {len(errors)} lookup(s) failed and were skipped"
    return {"status": status, "notes": notes, "packages": packages}
