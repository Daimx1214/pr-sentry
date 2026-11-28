"""F14 + F17 — Label decision table (spec Section 06) and the confidence gate.

First match wins. Any doubt rounds UP to needs-human.
"safe" means "no automated reason to worry" — never "approved".

  1. Any Critical finding (R1), OR injection (R11) combined with sensitive
     paths (R2/R3/R6 present)                       -> sentry:risky
  2. Tests failed / timed out, OR any High finding, OR LLM confidence below
     threshold, OR non-empty unknowns, OR diff above the hard size limit,
     OR agent error                                  -> sentry:needs-human
  3. Tests pass AND no High/Critical AND confidence >= threshold AND
     within size limits                              -> sentry:safe
"""
from __future__ import annotations

from .scanner import Finding

LABELS = {
    "safe": ("sentry:safe", "22C55E"),
    "needs-human": ("sentry:needs-human", "F59E0B"),
    "risky": ("sentry:risky", "EF4444"),
}
SENSITIVE_RULES = {"R2", "R3", "R6"}


def decide(findings: list[Finding], tests: dict | None, review,
           confidence_threshold: float, size: dict, limits,
           agent_error: str | None = None) -> tuple[str, list[str]]:
    """Returns (label_key, reasons). label_key in safe|needs-human|risky."""
    reasons: list[str] = []
    rules = {f.rule for f in findings}
    severities = {f.severity for f in findings}

    # Row 1 — risky
    if "Critical" in severities:
        crit = [f for f in findings if f.severity == "Critical"]
        reasons.append(f"Critical finding ({crit[0].rule} in {crit[0].file}:{crit[0].line})")
        return "risky", reasons
    if "R11" in rules and rules & SENSITIVE_RULES:
        reasons.append("prompt-injection text combined with sensitive paths "
                       f"({', '.join(sorted(rules & SENSITIVE_RULES))})")
        return "risky", reasons

    # Row 2 — needs-human
    if agent_error:
        reasons.append(f"agent error: {agent_error}")
        return "needs-human", reasons
    if tests is None:
        reasons.append("tests could not be run")
        return "needs-human", reasons
    if tests.get("status") in ("failed", "timeout", "error"):
        reasons.append(f"tests {tests.get('status')}"
                       + (f" ({tests.get('failed', 0)} failed)" if tests.get("failed") else ""))
        return "needs-human", reasons
    if "High" in severities:
        high = [f for f in findings if f.severity == "High"]
        reasons.append(f"High finding ({high[0].rule}: {high[0].note})")
        return "needs-human", reasons
    hard_lines = limits.max_diff_lines * 2
    hard_files = limits.max_files * 2
    if size.get("total_lines", 0) > hard_lines or size.get("files", 0) > hard_files:
        reasons.append(f"diff above hard size limit ({size.get('total_lines')} lines / "
                       f"{size.get('files')} files)")
        return "needs-human", reasons
    if review is None:
        reasons.append("no LLM review available (deterministic-only fallback); "
                       "a human should confirm")
        return "needs-human", reasons
    if review.confidence < confidence_threshold:  # F17 confidence gate
        reasons.append(f"LLM confidence {review.confidence:.2f} below threshold "
                       f"{confidence_threshold:.2f}")
        return "needs-human", reasons
    if review.unknowns:
        reasons.append(f"unresolved unknowns: {review.unknowns[0]}")
        return "needs-human", reasons

    # Row 3 — safe
    reasons.append("tests pass, no High/Critical findings, confidence "
                   f"{review.confidence:.2f} >= {confidence_threshold:.2f}")
    return "safe", reasons
