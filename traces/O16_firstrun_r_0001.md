# Trace r_0001 — PR #116 @ headsha00000

- Repo: local/fixtures
- Started: 2026-11-28T17:15:34Z · Ended: 2026-11-28T17:15:35Z · Duration: 1.17s
- **Outcome: DONE**
- Labels: sentry:safe
- Comment: none (dry-run)
- Tokens: 305 · Cost: $0.0

## Saw
```json
{
 "title": "PR #418: Bump date-utils and tidy logging",
 "author": "external-contributor",
 "files": 0,
 "diff_lines": 0,
 "issue": null,
 "commits": 1
}
```

## Decided
- **label** → sentry:safe (because: tests pass, no High/Critical findings, confidence 0.92 >= 0.70)

## Called
- `sandbox.checkout` — ok (1ms)
- `sandbox.run_tests` — ok (1159ms)
- `analysis.risk_scan` — ok (1ms)
- `llm.review[mock]` — ok (0ms)
- `github.upsert_comment` — dry-run (0ms) — no writes in dry-run/fixture mode
- `github.apply_label` — dry-run (0ms) — sentry:safe
- `github.post_status` — dry-run (0ms) — PR Sentry: success

## Got back
```json
{
 "tests": {
  "status": "passed",
  "passed": 3,
  "failed": 0
 },
 "findings": [],
 "llm": {
  "provider": "mock",
  "confidence": 0.92,
  "intent_match": "unknown"
 },
 "comment_preview": "<!-- pr-sentry:v1 run=r_0001 sha=headsha000000000000000000000000000000016 -->\n## \ud83d\udef0\ufe0f PR Sentry review \u00b7 safe\n**Why:** tests pass, no High/Critical findings, confidence 0.92 >= 0.70.\n\n### Summary\nDeterministic mock review of 'PR #418: Bump date-utils and tidy logging'. 0 scanner finding(s); tests: passed.\n\n### Tests\n`python3 -m pytest -q`: **passed** \u2014 3 passed, 0 failed, 0 skipped in 1.16s\n\n### Ris"
}
```
