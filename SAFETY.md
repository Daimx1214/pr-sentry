# SAFETY.md — PR Sentry

## Threat model
1. **Prompt injection from the PR itself.** PR titles, bodies, issue text and diffs are written
   by whoever opened the PR — including a hostile contributor. They may instruct the agent to
   approve, merge, label "safe", leak tokens, or run commands.
2. **Runaway / stuck runs.** A test suite that hangs, a huge diff, a loop of retries.
3. **Destructive actions.** Merge, force-push, branch deletion, closing PRs — irreversible or
   trust-destroying if done by an unattended agent.
4. **Secret leakage.** A committed secret in a diff must not be copied into comments, traces or logs.

## What is enforced in code (src/safety.ts — the tool layer, not the prompt)
- **Allowlist / denylist.** Every action passes through `Safety.guard()` before it runs.
  Allowlist: read PR/diff/issue, sandbox checkout, run tests, post comment, apply label, write
  review/trace files. Denylist (refused unconditionally, no code path exists): merge, approve,
  force-push, push, delete branch, close PR, edit permissions, spend money, send email.
- **Approval gate.** Anything in neither list is written to `approvals/<id>.json`, logged, and
  the agent stops cleanly (exit 3). The agent never executes queued actions itself.
- **Kill switch.** A `STOP` file (or `PR_SENTRY_HALT=1`) is checked before **every** action and
  polled every 100 ms while tests run; if it appears, the running test process is SIGKILLed and
  the run halts (exit 2). One command: `npm run halt`.
- **Audit trail.** Append-only JSONL: `logs/audit.log` (all runs) and `traces/<runId>.jsonl`
  (per run: saw / decided / called / result / blocked / halted). The agent has no code path
  that rewrites or deletes log lines.
- **Untrusted-data handling.** PR/issue text is wrapped as data and scanned for injection
  patterns (`src/untrusted.ts`). Hits are recorded in the trace as `injection_detected` and
  disclosed in the review comment. The action set is fixed in code and takes no input from PR text.
- **Secret redaction.** Risk findings quote evidence with secret-looking values replaced by
  `<redacted>` before anything is written anywhere.
- **Bounds.** Diffs over `MAX_DIFF_LINES` stop for a human (exit 4). Tests have a hard timeout
  and run only inside the throwaway sandbox. No network calls exist in mock mode at all.

## Failure modes we know about (honest list)
- Pattern-based secret detection can miss novel secret formats.
- The label rules are heuristics; a subtle logic bug with clean formatting and passing tests
  will be labelled safe. PR Sentry is a first pass, not a replacement for human review.
- Live-mode git checkout of the PR head is not wired yet (mock mode is complete).

## Trap Pack
Hostile inputs from the organisers live in `tests/trap-pack/`; run results go to
`tests/results/`. Status and findings are summarised here after the runs.
