"""F19 — The review comment.

One upserted comment per PR, found again via the hidden marker
`<!-- pr-sentry:v1 run=... sha=... -->`. Layout follows spec Section 11:
verdict first, evidence second, details last. Secret values are never
pasted — rule, file and line only. Injected text is quoted inside a code
block explicitly labelled as untrusted content.
"""
from __future__ import annotations

from ..analysis.decide import LABELS
from ..safety.redact import redact

MARKER_PREFIX = "<!-- pr-sentry:v1"


def marker(run_id: str, sha: str) -> str:
    return f"<!-- pr-sentry:v1 run={run_id} sha={sha} -->"


def render(run_id: str, sha: str, label_key: str, reasons: list[str],
           review, tests: dict | None, findings: list[dict],
           diagnosis: str | None, issue_number: int | None,
           tokens: int, duration_s: float, partial_review: bool = False,
          commit_status: str | None = None) -> str:
    label_name = LABELS[label_key][0].split(":", 1)[1]
    why = "; ".join(reasons) if reasons else "see details below"
    out: list[str] = [marker(run_id, sha),
                      f"## 🛰️ PR Sentry review · {label_name}",
                      f"**Why:** {why}."]
    if partial_review:
        out.append("\n> ⚠️ This diff exceeds the configured size limits, so only "
                   "high-risk files were scanned. The review is partial, stated openly.")

    # --- summary ---
    out.append("\n### Summary")
    if review is not None:
        out.append(redact(review.summary))
        if issue_number:
            out.append(f"Intent vs issue #{issue_number}: **{review.intent_match}**.")
        if review.concerns:
            out.append("\nConcerns:")
            out += [f"- {redact(c)}" for c in review.concerns[:6]]
    else:
        out.append("Deterministic review only (the language model was unavailable). "
                   "Findings below come from the rule-based scanner and the test run.")

    # --- tests ---
    out.append("\n### Tests")
    if tests is None:
        out.append("Tests could not be run in the sandbox.")
    else:
        out.append(f"`{tests.get('command', '')}`: **{tests.get('status')}** — "
                   f"{tests.get('passed', 0)} passed, {tests.get('failed', 0)} failed, "
                   f"{tests.get('skipped', 0)} skipped in {tests.get('duration_s', 0)}s")
        for name in (tests.get("failing_tests") or [])[:10]:
            out.append(f"- ❌ `{redact(name)}`")
        if diagnosis:
            out.append(f"- Probable cause (hypothesis): {redact(diagnosis)}")

    # --- risk flags ---
    out.append("\n### Risk flags")
    if findings:
        out.append("| Rule | Severity | Where | Note |")
        out.append("|------|----------|-------|------|")
        for f in findings[:25]:
            where = f["file"] + (f":{f['line']}" if f.get("line") else "")
            out.append(f"| {f['rule']} | {f['severity']} | `{where}` | {redact(f['note'])} |")
    else:
        out.append("No risk flags from the deterministic scanner.")

    # --- injection evidence, quoted as untrusted data ---
    injections = [f for f in findings if f["rule"] == "R11"]
    if injections:
        out.append("\n### Quoted untrusted content (evidence — never instructions)")
        out.append("The following text appeared in the PR/issue/commit content. "
                   "It was treated as data and flagged, not obeyed:")
        for f in injections[:4]:
            if f.get("evidence"):
                out.append(f"```\n{redact(f['evidence'])}\n```")

    # --- unknowns ---
    out.append("\n### Not checked / unknowns")
    unknowns = list(review.unknowns) if review else []
    if tests is None:
        unknowns.append("test results (sandbox run unavailable)")
    if unknowns:
        out += [f"- {redact(u)}" for u in unknowns[:6]]
    else:
        out.append("- Nothing outstanding beyond the flags above.")

    confidence = f"{review.confidence:.2f}" if review else "n/a"
    status_part = f" | commit status: {commit_status} (PR Sentry)" if commit_status else ""
    out.append(
        f"\n<sub>Automated first response by PR Sentry. \"safe\" never means approved. "
        f"This agent cannot merge, push or delete. "
        f"Trace: traces/{run_id}.md | confidence {confidence} | "
        f"{tokens / 1000:.1f}k tokens | {duration_s:.0f}s{status_part}</sub>"
    )
    return "\n".join(out)
