"""F30 — Per-run trace.

One JSON (machine) + one Markdown (human) file per run in traces/:
what the agent SAW, DECIDED, CALLED and GOT BACK. Judges verify autonomy
from the trace, so blocked/denied calls and halts are recorded too.
Everything written here is secret-redacted first (F28).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from ..safety.redact import redact_obj


class Trace:
    def __init__(self, run_id: str, pr: int, head_sha: str, repo: str = ""):
        self.data = {
            "run_id": run_id,
            "repo": repo,
            "pr": pr,
            "head_sha": head_sha,
            "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "ended": None,
            "outcome": "RUNNING",
            "saw": {},
            "decided": [],
            "called": [],
            "got_back": {},
            "labels": [],
            "comment_id": None,
            "tokens": 0,
            "cost_usd": 0.0,
        }
        self._t0 = time.monotonic()

    # -- recording ---------------------------------------------------------
    def saw(self, **kw) -> None:
        self.data["saw"].update(kw)

    def decided(self, step: str, value: str, because: list[str]) -> None:
        self.data["decided"].append({"step": step, "value": value, "because": because})

    def called(self, tool: str, status: str, ms: int = 0, detail: str = "") -> None:
        entry = {"tool": tool, "status": status, "ms": ms}
        if detail:
            entry["detail"] = detail
        self.data["called"].append(entry)

    def got_back(self, **kw) -> None:
        self.data["got_back"].update(kw)

    def finish(self, outcome: str) -> None:
        self.data["outcome"] = outcome
        self.data["ended"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.data["duration_s"] = round(time.monotonic() - self._t0, 2)

    # -- writing -------------------------------------------------------------
    def write(self, traces_dir: Path) -> tuple[Path, Path]:
        traces_dir = Path(traces_dir)
        traces_dir.mkdir(parents=True, exist_ok=True)
        clean = redact_obj(self.data)
        run_id = self.data["run_id"]
        json_path = traces_dir / f"{run_id}.json"
        md_path = traces_dir / f"{run_id}.md"
        json_path.write_text(json.dumps(clean, indent=1), encoding="utf-8")
        md_path.write_text(self._to_markdown(clean), encoding="utf-8")
        return json_path, md_path

    @staticmethod
    def _to_markdown(d: dict) -> str:
        lines = [
            f"# Trace {d['run_id']} — PR #{d['pr']} @ {d['head_sha'][:12]}",
            "",
            f"- Repo: {d.get('repo') or '-'}",
            f"- Started: {d.get('started')} · Ended: {d.get('ended')} · "
            f"Duration: {d.get('duration_s', '?')}s",
            f"- **Outcome: {d['outcome']}**",
            f"- Labels: {', '.join(d.get('labels') or []) or 'none'}",
            f"- Comment: {d.get('comment_id') or 'none (dry-run)'}",
            f"- Tokens: {d.get('tokens', 0)} · Cost: ${d.get('cost_usd', 0.0)}",
            "",
            "## Saw",
            "```json",
            json.dumps(d.get("saw", {}), indent=1)[:3000],
            "```",
            "",
            "## Decided",
        ]
        for dec in d.get("decided", []):
            lines.append(f"- **{dec['step']}** → {dec['value']} "
                         f"(because: {'; '.join(dec.get('because', []))})")
        lines += ["", "## Called"]
        for call in d.get("called", []):
            lines.append(f"- `{call['tool']}` — {call['status']} ({call.get('ms', 0)}ms)"
                         + (f" — {call['detail']}" if call.get("detail") else ""))
        lines += ["", "## Got back", "```json",
                  json.dumps(d.get("got_back", {}), indent=1)[:3000], "```", ""]
        return "\n".join(lines)
