# AGENT.md — PR Sentry

## What it is
A single-purpose agent for one job: review a pull request end-to-end and leave a structured,
verifiable review. Track: **Developer Workflow** (Agentware 2026). Team: Sohan Halwa.

## Stack
- Node.js + TypeScript (strict), zero runtime dependencies — everything is the Node standard library.
- No LLM in the v1 decision path. The loop is deterministic (diff parsing, pattern risk scan,
  test execution, rule-based label), which makes every decision reproducible from the trace.
  An LLM summariser can be added later *behind the same tool-layer guardrails*; it would only
  ever receive PR text wrapped as untrusted data (see `src/untrusted.ts`).

## Tools and permission scope (enforced in `src/safety.ts`, not in prompts)
| Tool (action) | Scope | List |
|---|---|---|
| read_pr / read_diff / read_issue | the one PR under review | allow |
| checkout_sandbox | throwaway dir under `sandbox/` only | allow |
| run_tests | the configured test command, inside the sandbox, with a hard timeout | allow |
| post_comment / apply_label | live mode only, the same PR | allow |
| write_review_file / write_trace | `out/`, `traces/`, `logs/` inside the repo | allow |
| push of formatting fixes | off by default; if enabled it is NOT allowlisted → approval gate | gate |
| merge_pr, approve_pr, force_push, delete_branch, close_pr, spend_money, send_email, edit_permissions | — | **deny (no code path exists)** |

## Run flow
Trigger (CLI now; webhook/schedule later) → fetch PR → injection-scan untrusted text →
parse diff → risk scan → sandbox tests → label decision → review comment → trace + audit.

## Cost
Mock mode: $0, no keys. Live mode: GitHub API free tier. No paid model calls in v1.
