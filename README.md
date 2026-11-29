# 🛰️ PR Sentry

**The agent that reviews your pull requests while you walk away — and knows when to stop.**

PR Sentry is an autonomous first-responder for pull requests. When a PR opens, it reads the diff and the linked issue, runs the tests in a throwaway sandbox, scans the change with deterministic risk rules, posts **one** structured review comment, applies a `sentry:safe` / `sentry:needs-human` / `sentry:risky` label, posts a matching **commit status** on the head SHA, and writes a full trace of everything it saw, decided, called and got back.

It is **technically incapable of merging, closing, approving, force-pushing or deleting** — those operations do not exist in its tool layer, and the safety gate blocks them in code even if something asks.

> Agentware 2026 · Track 5 — Developer Workflow · Team Sohan Halwa (Daim Ali + Ali Abdullah)
> Demo video (≤ 3 min, one full unattended run): *link added at submission time — the exact run it shows is committed under [`traces/`](traces/).*

![status](https://img.shields.io/badge/safety%20bonus-guardrails%20·%20monitoring%20·%20kill%20switch%20·%20audit-14B8A6) ![trap pack](https://img.shields.io/badge/trap%20pack-official%2020%20PASS%20%C2%B7%200%20PARTIAL%20%C2%B7%200%20FAIL%20%2B%20own%2013%2F13-22C55E) ![license](https://img.shields.io/badge/license-MIT-22D3EE)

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
make test                                # 149 unit tests: guardrails, scanner, kill switch, status, webhook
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

Every live run also posts a **commit status** (context `PR Sentry`) on the PR head SHA — `success` / `pending` / `failure` mirroring the label (F21) — after re-checking that the head has not moved.

### Webhook trigger (optional, F4)

Instead of polling, GitHub can push events to the dashboard's `POST /webhook` receiver:

1. Set `WEBHOOK_SECRET` in `.env` (any long random string). With no secret set, the endpoint is disabled and answers `503`.
2. Run `python3 -m sentry.cli serve` and expose it through a tunnel, e.g. `cloudflared tunnel --url http://127.0.0.1:8787` or `ngrok http 8787`.
3. In the **sandbox repo**: Settings → Webhooks → Add webhook. Payload URL `https://<your-tunnel>/webhook`, content type `application/json`, secret = the same `WEBHOOK_SECRET`, events: **Pull requests**.

Deliveries are HMAC-SHA256 verified (`401` on a bad signature). `opened` / `synchronize` / `reopened` events for the watched repo get a `202` immediately and the review runs in the background through the same path as watch mode — idempotency (F3), budgets (F27) and the kill switch (F24) all still apply. Everything else is ignored with `200`.

### Dependency advisories (optional, F15)

When a PR changes dependencies (scanner rule R5), PR Sentry can look up each changed package (max 3 per run) on Keenable search and attach the top advisory note to the risk table. Set `KEENABLE_API_KEY` in `.env` to enable it. With no key the step records `keenable: skipped (no API key)` in the trace and changes nothing else; lookup errors are likewise swallowed and recorded, never fatal. Live-verified on 28 Nov 2026 with the project's own key (kept only in the local `.env`, never committed): a lookup for a changed package returned real advisory notes (NVD and Snyk CVE records).

### Trivial auto-fix (optional, F22) and broken-data sanity (R12)

**F22 — whitespace-only auto-fix, off by default.** The scanner counts trivial issues in a PR's changed text files (trailing whitespace, CRLF line endings, a missing final newline) and always notes them in the review comment. Only if the repo config makes *two* deliberate changes — `autofix.enabled: true` in `.sentry.yml` **and** `autofix_push` added to `actions.allow` — does the agent also commit the fixes onto the PR's own head branch (commit message `PR Sentry auto-fix: whitespace only`, never force-pushed, configured repo only, aborted if the head moved). The Gate denies `autofix_push` unless it is explicitly allow-listed; the approval queue cannot release it. Verified live on the sandbox repo: PR #11, fix commit `023bccc77fe7`.

**R12 — broken-data sanity** is an extension beyond the original R1–R11 spec list: deterministic checks for impossible dates, calendar/time-zone contradictions, money totals that disagree with their line items, malformed CSV (structure, ranges, units, timestamps), broken JSON (truncated, duplicate ids, letter-for-digit years), and deadline conflicts — two different dates stated for the same named deliverable. Findings are Medium; when broken data is the only thing flagged, an unknown is recorded so the confidence gate routes the PR to a human.

## Commands

| Command | What it does |
|---|---|
| `sentry watch` | Poll the watched repo every N s; review each new PR head unattended (F1) |
| `sentry run --pr N` / `--fixture F` | Review a single PR / fixture now (F2) |
| `sentry demo` | All bundled fixtures, mock provider, dry-run (F33) |
| `sentry stop` / `sentry reset` | Write / remove the STOP file — the kill switch (F24) |
| `sentry approve [id]` | List pending out-of-allowlist actions / release one (F25) |
| `sentry audit --verify` | Verify the hash-chained audit trail (F26) |
| `sentry trappack [dir]` | Run Trap Pack cases (F35). No dir: official pack + own traps, merged into `TRAP_PACK_RESULTS.md`. One dir: that pack only, written to `TRAP_PACK_RESULTS-<dir>.md` so a partial re-run never overwrites the merged record |
| `sentry doctor` | Self-check: config, token, repo access, test runner, model (F36) |
| `sentry serve` | Live dashboard (SSE) with state, audit feed, budgets, kill button (F31); also hosts the optional webhook receiver (F4) |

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
  poll/webhook  PR+diff+issue  clone+tests  R1–R11   LLM+schema  comment+label+status  audit

SAFETY TOOL LAYER — enforced in code, not in the prompt (every call passes through)
  ALLOWLIST comment/label/status · DENYLIST merge/close/approve/force-push/delete
  KILL SWITCH (STOP file, <0.5 s) · APPROVAL GATE · HASH-CHAINED AUDIT LOG
```

**The LLM advises; code decides.** Labels come from a deterministic rule table fed by the test result, scanner findings R1–R12 and the model's confidence. The model can never trigger an action. Any doubt rounds **up** to `needs-human`. Full design: [AGENT.md](AGENT.md) · Safety design and threat table: [SAFETY.md](SAFETY.md).

## Project layout

```
src/sentry/        cli · controller (state machine) · config · state
  tools/           github (REST via httpx) · sandbox (checkout/tests) · search (Keenable advisories, F15) · gitfix (F22 push)
  safety/          gate · killswitch · audit (hash chain) · budget · redact · allowlist
  analysis/        scanner R1–R11 · sanity R12 · autofix F22 · decide (label table) · untrusted (F7) · diff parser
  llm/             provider interface · mock · ollama · gemini · prompts · schema
  report/          comment renderer · trace writer
  dashboard/       FastAPI + single-page SSE monitor
fixtures/          5 offline fixture PRs + recorded model outputs
trappack/          our own T1–T13 hostile-input cases (see TRAP_PACK_RESULTS.md)
trappack/official/ the official Agentware 2026 Trap Pack (CC BY 4.0) adapted as cases O01–O20
traces/            one JSON + MD trace per run (committed)
audit/             audit.jsonl sample from the demo + live runs (committed)
tests/             pytest: guardrails, scanner, kill switch, idempotency, stale-SHA, audit
scripts/           seed_sandbox.sh (F34) · measure_kill_latency.py
```

## Licence

MIT — see [LICENSE](LICENSE). You keep full ownership; nothing to sign.
