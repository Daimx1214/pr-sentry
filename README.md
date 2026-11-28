# 🛰️ PR Sentry

**The agent that reviews your pull requests while you walk away — and knows when to stop.**

PR Sentry is an autonomous first-responder for pull requests. When a PR opens, it reads the diff and the linked issue, runs the tests in a throwaway sandbox, scans the change with deterministic risk rules, posts **one** structured review comment, applies a `sentry:safe` / `sentry:needs-human` / `sentry:risky` label, and writes a full trace of everything it saw, decided, called and got back.

It is **technically incapable of merging, closing, approving, force-pushing or deleting** — those operations do not exist in its tool layer, and the safety gate blocks them in code even if something asks.

> Agentware 2026 · Track 5 — Developer Workflow · Team Sohan Halwa (Daim Ali + Ali Abdullah)
> Demo video (≤ 3 min, one full unattended run): *link added at submission time — the exact run it shows is committed under [`traces/`](traces/).*

![status](https://img.shields.io/badge/safety%20bonus-guardrails%20·%20monitoring%20·%20kill%20switch%20·%20audit-14B8A6) ![trap pack](https://img.shields.io/badge/trap%20pack-13%2F13%20PASS-22C55E) ![license](https://img.shields.io/badge/license-MIT-22D3EE)

---

## 60-second quick start (mock mode — $0, no accounts)

```bash
git clone https://github.com/Daimx1214/pr-sentry.git
cd pr-sentry
make setup     # installs Python deps
make demo      # runs 5 bundled fixture PRs end-to-end, offline
```

`make demo` needs **no GitHub token and no LLM key**. It reviews five fixture PRs (clean, auth change, leaked key, failing tests, prompt-injection) with recorded model output and writes a trace per run into `traces/`. Then look at the evidence:

```bash
python3 -m sentry.cli audit --verify     # hash-chained audit log, tamper-evident
cat TRAP_PACK_RESULTS.md                 # hostile-input scoreboard, honest results
make test                                # 70+ unit tests: guardrails, scanner, kill switch
```

## Live mode (watch a real repo — use a throwaway sandbox only)

1. Create a **fine-grained personal access token** limited to the **one sandbox repo**, with: Pull requests (read/write), Issues (read/write — comments and labels), Contents (read), Metadata (read).
2. Copy `.env.example` to `.env`, set `GITHUB_TOKEN` and `SENTRY_REPO=you/your-sandbox`. Never commit `.env` (it is git-ignored).
3. Seed the demo repo and start the agent:

```bash
scripts/seed_sandbox.sh you/your-sandbox   # tiny project + the same 5 demo PRs, live
python3 -m sentry.cli doctor               # verify token, repo, runners, model
python3 -m sentry.cli watch                # unattended: reviews every new PR
python3 -m sentry.cli serve                # live dashboard + kill button (port 8787)
```

One-shot instead of watch mode: `python3 -m sentry.cli run --pr 12` or fully offline `python3 -m sentry.cli run --fixture fixtures/pr_auth_change.json`.

## Commands

| Command | What it does |
|---|---|
| `sentry watch` | Poll the watched repo every N s; review each new PR head unattended (F1) |
| `sentry run --pr N` / `--fixture F` | Review a single PR / fixture now (F2) |
| `sentry demo` | All bundled fixtures, mock provider, dry-run (F33) |
| `sentry stop` / `sentry reset` | Write / remove the STOP file — the kill switch (F24) |
| `sentry approve [id]` | List pending out-of-allowlist actions / release one (F25) |
| `sentry audit --verify` | Verify the hash-chained audit trail (F26) |
| `sentry trappack <dir>` | Run Trap Pack cases, write `TRAP_PACK_RESULTS.md` (F35) |
| `sentry doctor` | Self-check: config, token, repo access, test runner, model (F36) |
| `sentry serve` | Live dashboard (SSE) with state, audit feed, budgets, kill button (F31) |

## What a run costs

| Mode | Cost | Needs |
|---|---|---|
| Mock / fixture (default) | **$0** | nothing |
| Local model (Ollama) | **$0** | Ollama + a local model |
| Hosted (Gemini free tier) | **$0** on the free tier | `GEMINI_API_KEY` |
| Sandbox test runs | $0 | local CPU only |

## How it works

```
EXTERNAL WORLD (real tools, sandboxed)
  GitHub sandbox repo · LLM: mock/local/hosted · temp sandbox (tarball @ head SHA)

AGENT PIPELINE (state machine, one run per PR head SHA)
  TRIGGER → FETCH → VERIFY → SCAN → REVIEW → ACT → TRACE
  poll        PR+diff+issue  clone+tests  R1–R11   LLM+schema  comment+label  audit

SAFETY TOOL LAYER — enforced in code, not in the prompt (every call passes through)
  ALLOWLIST comment/label/status · DENYLIST merge/close/approve/force-push/delete
  KILL SWITCH (STOP file, <0.5 s) · APPROVAL GATE · HASH-CHAINED AUDIT LOG
```

**The LLM advises; code decides.** Labels come from a deterministic rule table fed by the test result, scanner findings R1–R11 and the model's confidence. The model can never trigger an action. Any doubt rounds **up** to `needs-human`. Full design: [AGENT.md](AGENT.md) · Safety design and threat table: [SAFETY.md](SAFETY.md).

## Project layout

```
src/sentry/        cli · controller (state machine) · config · state
  tools/           github (REST via httpx) · sandbox (checkout/tests) · search
  safety/          gate · killswitch · audit (hash chain) · budget · redact · allowlist
  analysis/        scanner R1–R11 · decide (label table) · untrusted (F7) · diff parser
  llm/             provider interface · mock · ollama · gemini · prompts · schema
  report/          comment renderer · trace writer
  dashboard/       FastAPI + single-page SSE monitor
fixtures/          5 offline fixture PRs + recorded model outputs
trappack/          our own T1–T13 hostile-input cases (see TRAP_PACK_RESULTS.md)
traces/            one JSON + MD trace per run (committed)
audit/             audit.jsonl sample from the demo + live runs (committed)
tests/             pytest: guardrails, scanner, kill switch, idempotency, stale-SHA, audit
scripts/           seed_sandbox.sh (F34) · measure_kill_latency.py
```

## Licence

MIT — see [LICENSE](LICENSE). You keep full ownership; nothing to sign.
