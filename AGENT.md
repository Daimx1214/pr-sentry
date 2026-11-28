# AGENT.md — PR Sentry

## What the agent is

An autonomous pull-request first-responder (Agentware 2026, Track 5 — Developer Workflow, Team Sohan Halwa). One run per (repo, PR, head SHA): fetch → verify (sandbox tests) → scan (deterministic rules R1–R11) → review (LLM, advisory only) → act (one upserted comment + one label + one commit status) → trace. Triggers: polling watch mode (F1), one-shot CLI (F2), or an HMAC-verified GitHub webhook on the dashboard (F4, optional).

## Models and providers (F18)

The reviewer is swappable behind one interface (`src/sentry/llm/provider.py`). Chosen by `SENTRY_MODEL_PROVIDER` (or `model.provider` in `.sentry.yml`):

| Provider | Model | Cost | Notes |
|---|---|---|---|
| `mock` (default) | recorded / deterministic | $0 | Replays recorded outputs for fixtures; for live PRs it derives a transparent rule-based summary from scanner findings + test results. This is what judges run. |
| `ollama` | `qwen3:1.7b` default (`OLLAMA_MODEL`), any local model | $0 | Local inference at `OLLAMA_HOST` (default `http://localhost:11434`). Used for our own live runs (e.g. `qwen3-base`). |
| `gemini` | `gemini-2.0-flash` default (`GEMINI_MODEL`) | free tier | Only constructed when `GEMINI_API_KEY` is set. |

**Structured output (F16):** every provider must return JSON validated by a pydantic schema (`summary`, `intent_match`, `concerns`, `confidence` 0–1, `unknowns`). One retry on invalid output, then the run continues **deterministic-only** and the label decision treats the missing review as a reason for `needs-human`.

**Confidence gate (F17):** confidence below `model.confidence_threshold` (0.7) or any non-empty `unknowns` forces `sentry:needs-human`. The agent is rewarded for saying "I am not sure".

**Failed-build diagnosis (F12):** when tests fail, the provider reads the redacted log tail + diff excerpt and states a probable cause, always labelled **hypothesis** in the comment.

## Stack

- Python 3.11+, plain `httpx` REST calls to the GitHub API (explicit timeouts/retries)
- pydantic (LLM output, schemas), PyYAML (`.sentry.yml`)
- Own small state machine — no heavy agent framework, so every safety check has an obvious place
- Sandbox: GitHub tarball at the exact head SHA → temp dir → subprocess with a scrubbed environment (Docker not required)
- Dashboard: FastAPI + one HTML page, Server-Sent Events over the audit log
- Storage: JSONL audit chain + JSON state file + per-run trace files (all auditable, all committable)

## Tools the agent can call (permission scope)

Every tool call passes through the safety gate (`src/sentry/safety/gate.py`):

| Tool | Action class | Scope |
|---|---|---|
| `github.get_pr / get_diff / get_files / get_commits / get_issue / list_*` | fetch (internal) | the one watched repo, read-only |
| `sandbox.checkout / run_tests` | checkout / test (internal) | fresh temp dir, scrubbed env, hard timeout |
| `analysis.risk_scan` | scan (internal) | pure code over the diff |
| `llm.review / diagnose` | review (internal) | untrusted text only inside F7 data blocks |
| `github.post_comment / patch_comment` | **comment** (allowlist) | upsert by hidden marker — one comment per PR |
| `github.create_label / add_label / remove_label` | **label** (allowlist) | only the three `sentry:*` labels |
| `github.post_status` | **status** (allowlist) | commit status, context `PR Sentry`, on the PR head SHA only (F21) |
| `github.autofix_push` (git push via `tools/gitfix.py`) | **autofix_push** (allowlist-only, denied by default) | whitespace-only fix commit onto the PR's own head branch; needs `autofix.enabled: true` AND an explicit `autofix_push` entry in `actions.allow`; never force-push (F22) |
| `search.keenable_advisories` | fetch (internal) | optional dependency-advisory lookup, max 3 calls/run, never blocks (F15) |
| merge / close / approve / force-push / delete branch / edit workflow | **DENYLIST** | do not exist as tools; the gate blocks and audits any attempt |

GitHub token: fine-grained PAT scoped to the single sandbox repo (Pull requests RW, Issues RW, Contents R, Metadata R). In this repo's own live demo we used the `gh` CLI's token, stored only in the local git-ignored `.env`.

## What a judge needs

- **Mock mode (default):** nothing. No accounts, no keys. `make setup && make demo`.
- **Live mode:** a GitHub token as above + a throwaway repo (`scripts/seed_sandbox.sh` creates the demo PRs).
- **Optional:** `KEENABLE_API_KEY` enables the F15 dependency-advisory lookup. Live-verified on 28 Nov 2026: a key (named "pr-sentry") was created in the project's Keenable account and a real lookup through this client returned advisory notes (NVD/Snyk CVE records); the key lives only in the local `.env` and is never committed. Without a key the step degrades gracefully — the trace records `keenable: skipped (no API key)` and behaviour is otherwise identical. `WEBHOOK_SECRET` enables the F4 webhook trigger on the dashboard (see README).
- Expected run time: ~2–10 s per fixture PR; ~10–40 s per live PR (dominated by the sandbox test run). Token use per run: 0 (mock) to ~2–6k (hosted/local LLM); budget-capped by `.sentry.yml`.

## Known model limits

- The mock provider is not a model: its live-mode summaries are rule-derived and deliberately conservative.
- Small local models (1.7B class) sometimes return malformed JSON; the retry + deterministic fallback path exists precisely for that, and the fallback never labels a PR `safe` on its own.
- The LLM never decides labels and never sees a tool it could invoke; a fully fooled model can at worst write a wrong *summary* inside a comment whose label still comes from the rule table.
