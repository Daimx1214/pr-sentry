# PR Sentry

An unattended pull-request review agent. When a PR opens, PR Sentry reads the diff and the
linked issue, runs the test suite in a sandbox checkout, risk-scans every changed line, and
posts one structured review comment with a label — **safe**, **needs-human**, or **risky**.
It never merges, never approves, and never pushes. A human always makes the final call.

Built for **Agentware 2026** (Hackathon Raptors), **Developer Workflow** track, by **Team Sohan Halwa**
(Daim Ali + Ali Abdullah). All code written inside the Nov 27–30, 2026 window. MIT licensed.

## Quickstart (judges: under 15 minutes, $0, no tokens needed)

```bash
git clone <this repo> && cd pr-sentry
npm install
npm run sentry -- --mock --fixture fixtures/pr-risky.json   # the hostile one
npm run sentry -- --mock --fixture fixtures/pr-clean.json   # the friendly one
```

Mock mode is the **default**. It runs the full loop against local fixture PRs and a tiny
fixture repo, and writes the review comment to `out/` instead of posting it. No GitHub
token, no API key, no cost.

Every run leaves two receipts:
- `traces/<runId>.jsonl` — what the agent saw, decided, called, and got back, start to finish.
- `logs/audit.log` — the append-only audit trail across all runs.

## One unattended run, trigger to result

1. **Saw** the PR (title, body, author, linked issue) — treated as *untrusted data* and scanned for prompt injections.
2. **Saw** the diff, parsed with new-file line numbers.
3. **Risk-scanned** the diff: committed secrets, migrations/schema changes, auth/payment paths, deleted files, dependency changes, dynamic code execution — every finding with a `file:line` reference.
4. **Checked out** the code into a throwaway sandbox and **ran the tests** (kill switch polled throughout; STOP kills the test process mid-run).
5. **Decided** the label from findings + test result (deterministic rules, see `src/review.ts`).
6. **Wrote** the structured review (mock: `out/*.md`; live: a GitHub comment + label).

## Kill switch

```bash
npm run halt     # writes ./STOP - the agent halts BEFORE its next action, mid-run included
npm run resume   # removes it
```

The agent checks for the STOP file (or `PR_SENTRY_HALT=1`) before **every** action and while
tests run. Exit code `2` means "halted by kill switch".

## Live mode (optional)

Copy `.env.example` to `.env`, set `PR_SENTRY_MOCK=false`, a `GITHUB_TOKEN` (repo scope on the
watched repo only) and `GITHUB_REPO=owner/repo`, then:

```bash
npm run sentry -- --live --pr 42
```

## Exit codes

`0` ok · `1` error · `2` halted · `3` action queued for human approval · `4` stopped for a human (oversized diff) · `5` denylisted action attempted and refused

## Layout

```
src/        the agent (safety.ts is the guardrail layer - read it first)
fixtures/   mock PRs + the tiny repo mock-mode tests run against
traces/     per-run JSONL traces (real runs committed)
logs/       audit.log - append-only audit trail
tests/      Trap Pack (tests/trap-pack/) + results (tests/results/)
out/        mock-mode review comments
```

## Honest limitations

- The label rules are deterministic heuristics, not a trained model — they are tuned to over-flag rather than under-flag.
- Live-mode sandbox checkout currently reserves the directory; the full `git clone` of the PR head lands in the next iteration (mock mode is the judged path and is complete).
- The risk scanner is pattern-based; a secret format it has never seen can slip through. Findings say "possible" for a reason.
- PR Sentry reads one PR per invocation. Scheduling/webhook triggers are future work.

See `AGENT.md` for architecture and permissions, `SAFETY.md` for the threat model and what is enforced in code.
