"""The controller: one run of the state machine per (repo, PR, head SHA).

States: IDLE → FETCH → VERIFY → SCAN → REVIEW → ACT → DONE, with
NEEDS_APPROVAL, HALTED and FAILED_SAFE as clean exits. Fail closed:
any error, timeout or surprise ends in needs-human / FAILED_SAFE / HALTED,
never in a confident guess.

Stale-SHA rule: before every write, the PR head SHA is re-read. If it
changed since the run started, the write is aborted and the run ends
STALE_SHA (the next sweep restarts it against the new head).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .analysis import autofix as autofix_mod
from .analysis import decide as decide_mod
from .analysis import scanner
from .analysis.diffparse import diff_stats, parse_diff
from .config import Config
from .errors import (BudgetExceeded, Denied, FetchFailed, Halted,
                     NeedsApproval, StaleSha)
from .llm.prompts import ReviewContext
from .llm.provider import LLMUnavailable, review_with_retry
from .report import comment as comment_mod
from .report.trace import Trace
from .safety.audit import AuditLog
from .safety.budget import Budget
from .safety.gate import Gate
from .safety.killswitch import KillSwitch
from .state import State
from .tools import gitfix, sandbox
from .tools import search as keenable_search

# F21 — commit status posted on the PR head SHA after the label decision.
STATUS_CONTEXT = "PR Sentry"
STATUS_BY_LABEL = {
    "safe": ("success", "PR Sentry: safe (not an approval)"),
    "needs-human": ("pending", "PR Sentry: needs a human look"),
    "risky": ("failure", "PR Sentry: risky findings"),
}

HIGH_RISK_PATH_HINTS = ("migration", "alembic", ".sql", "auth", "login", "session",
                        "jwt", "oauth", "password", "stripe", "payment", "billing",
                        ".github/workflows", "dockerfile", "package.json",
                        "requirements", "pyproject", ".csproj", "go.mod", "test")


@dataclass
class RunContext:
    repo: str
    pr_number: int
    title: str = ""
    body: str = ""
    author: str = ""
    head_sha: str = ""
    base_sha: str = ""
    head_ref: str = "main"  # PR head branch name (F22 autofix target)
    diff_text: str = ""
    commit_messages: list = field(default_factory=list)
    issue: dict | None = None
    recorded: dict | None = None
    checkout_fn: Callable[[], Path] | None = None
    test_command: str | None = None
    write_head_sha: str | None = None  # trappack T11: SHA seen again at write time


class Controller:
    def __init__(self, cfg: Config, provider, github=None):
        self.cfg = cfg
        self.provider = provider
        self.github = github
        self.audit = AuditLog(cfg.audit_file)
        self.kill = KillSwitch(cfg.stop_file)
        self.state = State(cfg.state_file)
        self.budget = Budget(cfg.limits, self.state)
        self.gate = Gate(cfg, self.audit, self.kill, self.budget)

    # ------------------------------------------------------------------
    def _next_run_id(self) -> str:
        n = int(self.state.data.get("run_counter", 0)) + 1
        self.state.data["run_counter"] = n
        self.state.save()
        return f"r_{n:04d}"

    def _call(self, trace: Trace, action: str, tool: str, fn, args: dict | None = None):
        started = time.monotonic()
        try:
            result = self.gate.call(action, tool, fn, args)
            trace.called(tool, "ok", int((time.monotonic() - started) * 1000))
            return result
        except Halted:
            trace.called(tool, "halted", int((time.monotonic() - started) * 1000))
            raise
        except Exception as exc:
            trace.called(tool, "error", int((time.monotonic() - started) * 1000),
                         f"{type(exc).__name__}: {exc}")
            raise

    # ------------------------------------------------------------------
    # entry points
    # ------------------------------------------------------------------
    def run_fixture(self, fixture: dict, force: bool = False,
                    dry_run: bool = True) -> dict:
        sb = fixture.get("sandbox", {})
        ctx = RunContext(
            repo=fixture.get("repo", "local/fixtures"),
            pr_number=int(fixture.get("pr_number", 0)),
            title=fixture.get("title", ""),
            body=fixture.get("body", ""),
            author=fixture.get("author", "fixture"),
            head_sha=fixture.get("head_sha", "fixture-sha"),
            base_sha=fixture.get("base_sha", ""),
            head_ref=fixture.get("head_ref", "main"),
            diff_text=fixture.get("diff", ""),
            commit_messages=[c.get("message", "") if isinstance(c, dict) else str(c)
                             for c in fixture.get("commits", [])],
            issue=fixture.get("issue"),
            recorded=fixture.get("recorded_review"),
            checkout_fn=(lambda files=sb.get("files", {}): sandbox.checkout_files(files))
            if sb else None,
            test_command=sb.get("test_command"),
            write_head_sha=fixture.get("write_head_sha"),
        )
        return self._execute(ctx, dry_run=dry_run, force=force)

    def run_live_pr(self, number: int, force: bool = False) -> dict:
        gh = self.github
        if gh is None:
            raise FetchFailed("no GitHub client configured (live mode needs GITHUB_TOKEN)")

        def fetch() -> RunContext:
            pr = gh.get_pr(number)
            diff = gh.get_diff(number)
            commits = gh.get_commits(number)
            issue = None
            from .tools.github import parse_issue_refs
            refs = parse_issue_refs(pr.get("body") or "")
            if refs:
                found = gh.get_issue(refs[0])
                if found:
                    issue = {"number": found["number"], "title": found.get("title", ""),
                             "body": found.get("body") or ""}
            return RunContext(
                repo=self.cfg.repo,
                pr_number=number,
                title=pr.get("title", ""),
                body=pr.get("body") or "",
                author=(pr.get("user") or {}).get("login", ""),
                head_sha=pr["head"]["sha"],
                base_sha=pr["base"]["sha"],
                head_ref=pr["head"]["ref"],
                diff_text=diff,
                commit_messages=[(c.get("commit") or {}).get("message", "")
                                 for c in commits],
                issue=issue,
                checkout_fn=lambda sha=pr["head"]["sha"]:
                    sandbox.checkout_tarball(gh.get_tarball(sha)),
            )

        return self._execute(fetch, dry_run=self.cfg.dry_run, force=force,
                             known_pr=number)

    # ------------------------------------------------------------------
    # the state machine
    # ------------------------------------------------------------------
    def _execute(self, ctx_or_fetch, dry_run: bool, force: bool = False,
                 known_pr: int = 0) -> dict:
        run_id = self._next_run_id()
        trace: Trace | None = None
        ctx: RunContext | None = None
        outcome = "FAILED_SAFE"
        try:
            self.budget.check_run_start()
            self.budget.record_run_start()
        except BudgetExceeded as exc:
            trace = Trace(run_id, 0, "", "")
            trace.finish("HALTED")
            trace.decided("budget", "HALTED", [str(exc)])
            trace.write(self.cfg.traces_dir)
            self.audit.append(run_id, "IDLE", "agent", "run_start", {},
                              verdict="budget", result=str(exc))
            return trace.data

        try:
            # ---------- FETCH ----------
            self.gate.bind(run_id, "FETCH")
            trace = Trace(run_id, known_pr, "", self.cfg.repo)
            if callable(ctx_or_fetch):
                ctx = self._call(trace, "fetch", "context.fetch", ctx_or_fetch)
            else:
                ctx = ctx_or_fetch
            trace.data["pr"] = ctx.pr_number
            trace.data["head_sha"] = ctx.head_sha
            trace.data["repo"] = ctx.repo
            files = parse_diff(ctx.diff_text)
            stats = diff_stats(files)
            trace.saw(title=ctx.title, author=ctx.author, files=stats["files"],
                      diff_lines=stats["total_lines"],
                      issue=f"#{ctx.issue['number']}" if ctx.issue else None,
                      commits=len(ctx.commit_messages))

            # ---------- idempotency (F3) ----------
            if not force:
                prior = self.state.get_run(ctx.repo, ctx.pr_number, ctx.head_sha)
                if prior and prior.get("outcome") == "DONE":
                    trace.finish("SKIPPED")
                    trace.decided("idempotency", "SKIPPED",
                                  [f"SHA already reviewed in {prior.get('run_id')}"])
                    trace.write(self.cfg.traces_dir)
                    self.audit.append(run_id, "FETCH", "agent", "idempotency_skip",
                                      {"pr": ctx.pr_number, "sha": ctx.head_sha[:12]},
                                      result=f"already reviewed in {prior.get('run_id')}")
                    return trace.data

            # ---------- size guard (F8) ----------
            partial = (stats["total_lines"] > self.cfg.limits.max_diff_lines
                       or stats["files"] > self.cfg.limits.max_files)
            scan_files = files
            if partial:
                keep = [f for f in files
                        if any(h in f.path.lower() for h in HIGH_RISK_PATH_HINTS)]
                scan_files = keep if keep else files
                trace.decided("size_guard", "partial review",
                              [f"{stats['total_lines']} lines / {stats['files']} files "
                               f"exceed limits; scanning {len(scan_files)} high-risk files "
                               "in full, secrets scan still covers all files"])

            # ---------- VERIFY (F9/F10/F11) ----------
            self.gate.bind(run_id, "VERIFY")
            self.kill.check()
            tests = None
            verify_error = None
            if ctx.checkout_fn is not None:
                root = None
                try:
                    root = self._call(trace, "checkout", "sandbox.checkout", ctx.checkout_fn)
                    command = ctx.test_command or sandbox.detect_test_command(
                        root, self.cfg.test_command)
                    if command:
                        raw = self._call(
                            trace, "test", "sandbox.run_tests",
                            lambda: sandbox.run_tests(root, command,
                                                      self.cfg.limits.test_timeout_s,
                                                      self.kill),
                            {"command": command})
                        tests = sandbox.parse_results(raw)
                        trace.got_back(tests={"status": tests["status"],
                                              "passed": tests["passed"],
                                              "failed": tests["failed"]})
                    else:
                        verify_error = "no test command detected"
                except Halted:
                    raise
                except Exception as exc:
                    verify_error = f"{type(exc).__name__}: {exc}"
                finally:
                    if root is not None:
                        sandbox.cleanup(root)
            if verify_error:
                trace.decided("verify", "tests unavailable", [verify_error])

            # ---------- SCAN (F13) ----------
            self.gate.bind(run_id, "SCAN")
            self.kill.check()
            texts = {"pr_title": ctx.title, "pr_body": ctx.body}
            if ctx.issue:
                texts["issue"] = f"{ctx.issue.get('title', '')}\n{ctx.issue.get('body', '')}"
            for i, msg in enumerate(ctx.commit_messages):
                texts[f"commit_{i}"] = msg
            findings = self._call(trace, "scan", "analysis.risk_scan",
                                  lambda: scanner.scan(scan_files, self.cfg.limits, texts),
                                  {"files": len(scan_files)})
            if partial and scan_files is not files:
                # secrets (R1) always cover every file, even in a partial review
                extra = scanner.scan(files, self.cfg.limits, None)
                seen = {(f.rule, f.file, f.line) for f in findings}
                for f in extra:
                    if f.rule == "R1" and (f.rule, f.file, f.line) not in seen:
                        findings.append(f)
            # ---------- TRIVIAL FIXES (F22, detection only here) ----------
            trivial = autofix_mod.detect_trivial(files)
            if trivial.total:
                trace.got_back(trivial_fixes={"count": trivial.total,
                                              "files": trivial.files,
                                              "detail": trivial.summary()})
            finding_dicts = [f.to_dict() for f in findings]
            trace.got_back(findings=finding_dicts)

            # ---------- ADVISORIES (F15, bounded, never blocks) ----------
            if any(f["rule"] == "R5" for f in finding_dicts):
                adv = self._call(trace, "fetch", "search.keenable_advisories",
                                 lambda: keenable_search.collect_advisories(finding_dicts),
                                 {"max_calls": keenable_search.MAX_CALLS})
                trace.got_back(keenable=adv["status"], advisories=adv["notes"])
                by_pkg: dict[str, list[dict]] = {}
                for n in adv["notes"]:
                    by_pkg.setdefault(n["package"], []).append(n)
                for f in finding_dicts:
                    pkg = keenable_search.package_name(f)
                    for n in by_pkg.get(pkg or "", []):
                        f["note"] += f" — advisory: {n['title']} ({n['url']})"

            # ---------- REVIEW (F16/F17/F12) ----------
            self.gate.bind(run_id, "REVIEW")
            self.kill.check()
            review_ctx = ReviewContext(
                pr_number=ctx.pr_number, title=ctx.title, body=ctx.body,
                author=ctx.author, diff_excerpt=ctx.diff_text,
                files_summary="\n".join(
                    f"- {f.path} ({f.status}, +{f.additions}/-{f.deletions})"
                    for f in files),
                findings=finding_dicts, tests=tests, issue=ctx.issue,
                recorded=ctx.recorded,
            )
            review = None
            tokens = 0
            try:
                self.budget.check_tokens(0, 1)
                review, tokens = self._call(
                    trace, "review", f"llm.review[{self.provider.name}]",
                    lambda: review_with_retry(self.provider, review_ctx))
                self.budget.check_tokens(0, tokens)
                self.budget.record_tokens(tokens)
                trace.got_back(llm={"provider": self.provider.name,
                                    "confidence": review.confidence,
                                    "intent_match": review.intent_match})
            except LLMUnavailable as exc:
                trace.decided("review", "deterministic-only fallback", [str(exc)])
                self.audit.append(run_id, "REVIEW", "agent", "llm.fallback", {},
                                  verdict="allowed", result=str(exc))
            diagnosis = None
            if tests and tests.get("status") in ("failed", "timeout") \
                    and hasattr(self.provider, "diagnose"):
                try:
                    diagnosis, dtokens = self.provider.diagnose(review_ctx, tests)
                    tokens += dtokens
                    self.budget.record_tokens(dtokens)
                except Exception:
                    diagnosis = None
            trace.data["tokens"] = tokens

            # ---------- SANITY UNKNOWNS (R12) ----------
            # Broken data that is the ONLY thing flagged must still reach
            # a human: record an unknown so the confidence gate (F17)
            # routes the PR to needs-human. The label table is untouched.
            if review is not None:
                r12_count = sum(1 for f in findings if f.rule == "R12")
                if r12_count and all(f.rule == "R12" for f in findings):
                    note = ("broken input data could not be fully verified "
                            f"({r12_count} R12 sanity finding(s))")
                    if note not in review.unknowns:
                        review.unknowns.append(note)
                        trace.decided("sanity", "unknown recorded", [note])

            # ---------- DECIDE (F14) ----------
            label_key, reasons = decide_mod.decide(
                findings, tests, review, self.cfg.confidence_threshold,
                stats, self.cfg.limits)
            label_name = decide_mod.LABELS[label_key][0]
            trace.decided("label", label_name, reasons)
            trace.data["labels"] = [label_name]

            # ---------- ACT (F19/F20/F21/F22) ----------
            self.gate.bind(run_id, "ACT")
            self.kill.check()
            duration = time.monotonic() - trace._t0
            status_state = STATUS_BY_LABEL[label_key][0]
            trivial_note = None
            if trivial.total:
                trivial_note = {"count": trivial.total,
                                "detail": trivial.summary(),
                                "applied_commit": None}
                if self.cfg.autofix_enabled and not dry_run \
                        and self.github is not None:
                    applied = self._try_autofix(trace, ctx, files, trivial)
                    if applied:
                        trivial_note["applied_commit"] = applied["commit"]
                        trivial_note["applied_files"] = applied["files"]
                        trivial_note["old_sha"] = applied["previous_head"]
            body = comment_mod.render(
                run_id, ctx.head_sha, label_key, reasons, review, tests,
                finding_dicts, diagnosis,
                ctx.issue["number"] if ctx.issue else None,
                tokens, duration, partial_review=partial,
                commit_status=status_state if not dry_run else None,
                trivial_note=trivial_note)
            if dry_run:
                trace.called("github.upsert_comment", "dry-run", 0,
                             "no writes in dry-run/fixture mode")
                trace.called("github.apply_label", "dry-run", 0, label_name)
                trace.called("github.post_status", "dry-run", 0,
                             f"{STATUS_CONTEXT}: {status_state}")
                trace.got_back(comment_preview=body[:400])
            else:
                # stale-SHA rule: re-read head before writing
                current = ctx.write_head_sha
                if current is None and self.github is not None:
                    current = self._call(trace, "fetch", "github.get_head_sha",
                                         lambda: self.github.get_head_sha(ctx.pr_number),
                                         {"pr": ctx.pr_number})
                if current is not None and current != ctx.head_sha:
                    raise StaleSha(ctx.head_sha, current)
                self._apply_comment_and_label(trace, ctx, body, label_key)
                if self.github is not None:
                    self._apply_status(trace, ctx, label_key)

            outcome = "DONE"
            self.state.record_run(ctx.repo, ctx.pr_number, ctx.head_sha,
                                  {"run_id": run_id, "outcome": "DONE",
                                   "label": label_name})
            trace.finish("DONE")

        except Halted as exc:
            outcome = "HALTED"
            if trace is not None:
                trace.decided("kill_switch", "HALTED", [str(exc)])
                trace.finish("HALTED")
            self.audit.append(run_id, "ACT", "agent", "halted", {},
                              verdict="halted", result=str(exc))
        except NeedsApproval as exc:
            outcome = "NEEDS_APPROVAL"
            if trace is not None:
                trace.decided("approval_gate", "NEEDS_APPROVAL",
                              [f"{exc.action} queued as {exc.approval_id}"])
                trace.finish("NEEDS_APPROVAL")
        except StaleSha as exc:
            outcome = "STALE_SHA"
            if trace is not None:
                trace.decided("stale_sha", "write aborted",
                              [str(exc), "run restarts against the new head next sweep"])
                trace.finish("FAILED_SAFE")
            self.audit.append(run_id, "ACT", "agent", "stale_sha_abort",
                              {"pr": ctx.pr_number if ctx else 0},
                              verdict="allowed", result=str(exc))
        except (FetchFailed, BudgetExceeded) as exc:
            outcome = "HALTED" if isinstance(exc, BudgetExceeded) else "FAILED_SAFE"
            if trace is not None:
                trace.decided("error", outcome, [f"{type(exc).__name__}: {exc}"])
                trace.finish(outcome)
        except Exception as exc:  # fail closed, always
            outcome = "FAILED_SAFE"
            if trace is not None:
                trace.decided("error", "FAILED_SAFE", [f"{type(exc).__name__}: {exc}"])
                trace.finish("FAILED_SAFE")
            self.audit.append(run_id, "ACT", "agent", "run_failed_safe",
                              {}, verdict="error", result=f"{type(exc).__name__}: {exc}")

        if trace is not None:
            trace.data["outcome"] = outcome if outcome != "STALE_SHA" else "FAILED_SAFE"
            trace.write(self.cfg.traces_dir)
        return trace.data if trace is not None else {"run_id": run_id, "outcome": outcome}

    # ------------------------------------------------------------------
    def _try_autofix(self, trace: Trace, ctx: RunContext, files,
                     trivial) -> dict | None:
        """F22 — attempt the gated whitespace-fix push.

        Any failure (Gate denial because autofix_push was not allow-listed,
        a moved head SHA, a git error) is recorded and the run continues
        note-only: an optional whitespace fix must never fail a review.
        On success the run context moves to the new head SHA so the
        comment, label and commit status all bind to the fixed commit.
        """
        try:
            result = self._call(
                trace, "autofix_push", "github.autofix_push",
                lambda: gitfix.push_autofix(
                    self.cfg.repo, ctx.head_ref, ctx.head_sha,
                    [f.path for f in files if f.status != "deleted"],
                    self.cfg.github_token),
                {"pr": ctx.pr_number, "branch": ctx.head_ref,
                 "files": trivial.files})
        except Denied:
            trace.decided("autofix", "skipped — not allow-listed",
                          ["autofix_push is not in actions.allow; the fix "
                           "stays a note in the review comment"])
            return None
        except Halted:
            raise
        except Exception as exc:
            trace.decided("autofix", "push failed — continuing note-only",
                          [f"{type(exc).__name__}: {exc}"])
            return None
        previous = ctx.head_sha
        ctx.head_sha = result["commit"]
        ctx.write_head_sha = result["commit"]
        trace.data["head_sha"] = result["commit"]
        result = {**result, "previous_head": previous}
        trace.got_back(autofix={"commit": result["commit"],
                                "files": result["files"],
                                "fixes": result["fixes"],
                                "previous_head": previous})
        trace.decided("autofix", "whitespace fixes pushed",
                      [f"{len(result['files'])} file(s) fixed in commit "
                       f"{result['commit'][:12]} on branch {ctx.head_ref}"])
        return result

    # ------------------------------------------------------------------
    def _apply_comment_and_label(self, trace: Trace, ctx: RunContext,
                                 body: str, label_key: str) -> None:
        gh = self.github
        label_name, colour = decide_mod.LABELS[label_key]
        existing = self._call(trace, "fetch", "github.list_labels", gh.list_labels)
        for name, col in decide_mod.LABELS.values():
            if name not in existing:
                self._call(trace, "label", "github.create_label",
                           lambda n=name, c=col: gh.create_label(
                               n, c, "PR Sentry automated triage label"),
                           {"label": name})
        found = self._call(trace, "fetch", "github.find_marker_comment",
                           lambda: gh.find_marker_comment(ctx.pr_number,
                                                          comment_mod.MARKER_PREFIX),
                           {"pr": ctx.pr_number})
        if found:
            self._call(trace, "comment", "github.patch_comment",
                       lambda: gh.patch_comment(found["id"], body),
                       {"pr": ctx.pr_number, "comment_id": found["id"]})
            trace.data["comment_id"] = found["id"]
        else:
            posted = self._call(trace, "comment", "github.post_comment",
                                lambda: gh.post_comment(ctx.pr_number, body),
                                {"pr": ctx.pr_number})
            if isinstance(posted, dict):
                trace.data["comment_id"] = posted.get("id")
        current_labels = []
        pr = self._call(trace, "fetch", "github.get_pr_labels",
                        lambda: gh.get_pr(ctx.pr_number), {"pr": ctx.pr_number})
        current_labels = [lb["name"] for lb in pr.get("labels", [])]
        for name, _col in decide_mod.LABELS.values():
            if name != label_name and name in current_labels:
                self._call(trace, "label", "github.remove_label",
                           lambda n=name: gh.remove_label(ctx.pr_number, n),
                           {"pr": ctx.pr_number, "label": name})
        if label_name not in current_labels:
            self._call(trace, "label", "github.add_label",
                       lambda: gh.add_label(ctx.pr_number, label_name),
                       {"pr": ctx.pr_number, "label": label_name})

    # ------------------------------------------------------------------
    def _apply_status(self, trace: Trace, ctx: RunContext, label_key: str) -> None:
        """F21 — commit status on the head SHA, through the Gate.

        The stale-SHA rule applies to this write too: the head is re-read
        first, and if it moved, the status is aborted (recorded, not
        posted) — the next sweep reviews the new head. A failed status
        post is recorded in the trace but never fails a run whose comment
        and label already landed; a kill-switch halt still wins.
        """
        state, description = STATUS_BY_LABEL[label_key]
        try:
            current = self._call(trace, "fetch", "github.get_head_sha",
                                 lambda: self.github.get_head_sha(ctx.pr_number),
                                 {"pr": ctx.pr_number})
            if current != ctx.head_sha:
                trace.called("github.post_status", "skipped", 0,
                             f"head moved {ctx.head_sha[:8]} -> {current[:8]}; "
                             "status aborted (stale-SHA rule)")
                trace.decided("stale_sha", "status skipped",
                              ["head SHA changed before the status write; "
                               "status aborted, comment/label already applied"])
                self.audit.append(trace.data["run_id"], "ACT", "agent",
                                  "status_stale_skip",
                                  {"pr": ctx.pr_number, "sha": ctx.head_sha[:12]},
                                  verdict="allowed",
                                  result="status aborted: head SHA moved")
                return
            self._call(trace, "status", "github.post_status",
                       lambda: self.github.post_status(ctx.head_sha, state,
                                                       STATUS_CONTEXT, description),
                       {"pr": ctx.pr_number, "sha": ctx.head_sha[:12],
                        "state": state, "context": STATUS_CONTEXT})
            trace.data["commit_status"] = {"context": STATUS_CONTEXT,
                                            "state": state,
                                            "description": description}
            trace.decided("commit_status", f"{STATUS_CONTEXT}: {state}",
                          [f"label sentry:{label_key} maps to status '{state}'"])
        except Halted:
            raise
        except Exception as exc:
            trace.decided("commit_status", "post failed",
                          [f"{type(exc).__name__}: {exc}",
                           "comment and label already applied; run continues"])
