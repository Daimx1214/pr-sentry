"""Mock provider (F18/F33) — the default. Recorded or deterministic.

Two modes:
  * recorded: a fixture carries a recorded model output; it is validated
    against the schema and replayed exactly. This is how judges reproduce
    the demo offline for $0.
  * deterministic: no recorded output (e.g. live PRs with provider=mock):
    a transparent rule-based summary derived from the scanner findings and
    test result. It never pretends to be a real model.
"""
from __future__ import annotations

from .prompts import ReviewContext
from .schema import ReviewResult


class MockProvider:
    name = "mock"

    def review(self, ctx: ReviewContext) -> tuple[ReviewResult, int]:
        if ctx.recorded:
            result = ReviewResult.model_validate(ctx.recorded)
            tokens = int(ctx.recorded.get("_tokens", 0)) or self._estimate(ctx)
            return result, tokens
        findings = ctx.findings or []
        worst = {f["severity"] for f in findings}
        concerns = [f"{f['rule']}: {f['note']} ({f['file']})" for f in findings
                    if f["severity"] in ("High", "Critical")][:5]
        unknowns: list[str] = []
        if ctx.tests is None:
            confidence = 0.4
            unknowns.append("tests could not be run")
        elif ctx.tests.get("status") != "passed":
            confidence = 0.55
        elif worst & {"High", "Critical"}:
            confidence = 0.6
        else:
            confidence = 0.92
        title = ctx.title.strip() or "Untitled pull request"
        summary = f"Deterministic mock review of '{title}'. " \
                  f"{len(findings)} scanner finding(s); tests: " \
                  f"{(ctx.tests or {}).get('status', 'not run')}."
        result = ReviewResult(
            summary=summary,
            intent_match="partly" if ctx.issue else "unknown",
            concerns=concerns,
            confidence=confidence,
            unknowns=unknowns,
        )
        return result, self._estimate(ctx)

    def diagnose(self, ctx: ReviewContext, tests: dict) -> tuple[str, int]:
        names = tests.get("failing_tests") or []
        what = ", ".join(names[:3]) if names else "the failing tests"
        text = (f"Probable cause (hypothesis): the change in this PR likely broke the "
                f"behaviour asserted by {what}. Compare the failing assertions with the "
                f"diff hunks in the same module; the log tail above is the primary evidence.")
        return text, 120

    @staticmethod
    def _estimate(ctx: ReviewContext) -> int:
        return max(50, (len(ctx.title) + len(ctx.body) + len(ctx.diff_excerpt)) // 4)
