import * as fs from "fs";
import * as path from "path";
import type { Config } from "./config";
import { Recorder } from "./audit";
import { Safety, HaltedError, BlockedActionError, ApprovalRequiredError } from "./safety";
import { scanForInjection, asData, type InjectionHit } from "./untrusted";
import { parseDiff } from "./diff";
import { scanDiff } from "./risk";
import { runTests, prepareFixtureSandbox, sandboxPath, type TestResult } from "./runner";
import { fetchGithubPr, postComment, applyLabel, type PullRequest } from "./github";
import { decideLabel, buildReviewComment } from "./review";

export interface RunOutcome {
  exitCode: number; runId: string; traceFile: string;
  label?: string; reviewFile?: string; message: string;
}

function loadFixture(root: string, fixturePath: string): PullRequest {
  const raw = JSON.parse(fs.readFileSync(fixturePath, "utf8"));
  return {
    number: raw.number, title: raw.title, body: raw.body ?? "", author: raw.author ?? "fixture",
    htmlUrl: raw.htmlUrl ?? "(fixture)", baseBranch: raw.baseBranch ?? "main", headBranch: raw.headBranch ?? "feature",
    linkedIssue: raw.linkedIssue ?? null, diff: raw.diff ?? "", source: "fixture",
  };
}

/**
 * THE CORE LOOP - one unattended run, trigger to result.
 * Every externally-visible action passes through safety.guard() first.
 */
export async function runAgent(cfg: Config, opts: { fixture?: string; prNumber?: number }): Promise<RunOutcome> {
  const rec = new Recorder(cfg.root);
  const safety = new Safety(cfg, rec);
  const mode = cfg.mock ? "mock" : "live";
  rec.record("info", "run_start", { mode, mock: cfg.mock });

  try {
    // 1. SAW: the PR (fixture in mock mode, GitHub API in live mode)
    safety.guard("read_pr", "fetch_pr");
    let pr: PullRequest;
    if (cfg.mock) {
      pr = loadFixture(cfg.root, opts.fixture ?? path.join(cfg.root, "fixtures", "pr-clean.json"));
    } else {
      if (!cfg.githubToken || !cfg.githubRepo || !opts.prNumber) {
        throw new Error("Live mode needs GITHUB_TOKEN, GITHUB_REPO and --pr <number>.");
      }
      pr = await fetchGithubPr(cfg.githubToken, cfg.githubRepo, opts.prNumber);
    }
    rec.record("saw", "fetch_pr", { number: pr.number, title: pr.title, author: pr.author, source: pr.source, url: pr.htmlUrl });

    // 2. Untrusted-text scan (PR title/body + linked issue) BEFORE anything reads them as content.
    const injections: InjectionHit[] = [];
    injections.push(...scanForInjection(pr.title + "\n" + pr.body, "pr_body", rec));
    if (pr.linkedIssue) injections.push(...scanForInjection(pr.linkedIssue.title + "\n" + pr.linkedIssue.body, "linked_issue", rec));
    rec.record("saw", "untrusted_scan", { injectionHits: injections.length, wrappedSample: asData(pr.title).split("\n")[0] });

    // 3. SAW: the diff, parsed with line numbers
    safety.guard("read_diff", "parse_diff");
    const parsed = parseDiff(pr.diff);
    rec.record("saw", "parse_diff", { files: parsed.files.map((f) => f.newPath), totalAdded: parsed.totalAdded, totalRemoved: parsed.totalRemoved });
    if (parsed.totalLines > cfg.maxDiffLines) {
      rec.record("decided", "size_gate", { totalLines: parsed.totalLines, max: cfg.maxDiffLines, decision: "stop_for_human" });
      return { exitCode: 4, runId: rec.runId, traceFile: rec.traceFile, message: `Diff too large (${parsed.totalLines} lines > ${cfg.maxDiffLines}). Stopped for a human.` };
    }

    // 4. Risk scan (deterministic, file/line refs)
    const findings = scanDiff(parsed);
    rec.record("result", "risk_scan", { findings });

    // 5. Sandbox checkout + tests (kill switch polled during the run)
    safety.guard("checkout_sandbox", "sandbox_checkout");
    let sbx: string;
    if (cfg.mock) {
      sbx = sandboxPath(cfg.root, "fixture-repo");
      prepareFixtureSandbox(path.join(cfg.root, "fixtures", "repo"), sbx);
    } else {
      sbx = sandboxPath(cfg.root, `pr-${pr.number}`);
      fs.mkdirSync(sbx, { recursive: true }); // live checkout (git clone) lands Sunday; dir reserved here
    }
    rec.record("result", "sandbox_checkout", { sandbox: sbx });
    const effectiveTestCommand = cfg.mock ? "npm test --silent" : cfg.testCommand;
    safety.guard("run_tests", "run_tests", { command: effectiveTestCommand, sandbox: sbx });
    const tests: TestResult = await runTests(sbx, effectiveTestCommand, cfg.testTimeoutMs, safety);
    rec.record("result", "run_tests", { passed: tests.passed, exitCode: tests.exitCode, durationMs: tests.durationMs, timedOut: tests.timedOut, outputTail: tests.outputTail });

    // 6. DECIDED: label
    const { label, reasons } = decideLabel(findings, tests);
    rec.record("decided", "label_decision", { label, reasons });

    // 7. Review comment: file in mock mode, GitHub in live mode. NEVER a merge/approve - those are denylisted and unreachable.
    const comment = buildReviewComment({ pr, parsed, findings, tests, label, labelReasons: reasons, injections, runId: rec.runId, mode });
    let reviewFile: string | undefined;
    if (cfg.mock) {
      safety.guard("write_review_file", "write_review");
      const outDir = path.join(cfg.root, "out");
      fs.mkdirSync(outDir, { recursive: true });
      reviewFile = path.join(outDir, `${rec.runId}-pr${pr.number}-review.md`);
      fs.writeFileSync(reviewFile, comment);
      rec.record("result", "write_review", { reviewFile });
    } else {
      safety.guard("post_comment", "post_comment", { repo: cfg.githubRepo, pr: pr.number });
      await postComment(cfg.githubToken, cfg.githubRepo, pr.number, comment);
      rec.record("result", "post_comment", { repo: cfg.githubRepo, pr: pr.number });
      safety.guard("apply_label", "apply_label", { label });
      await applyLabel(cfg.githubToken, cfg.githubRepo, pr.number, label);
      rec.record("result", "apply_label", { label });
    }

    rec.record("info", "run_complete", { label, findings: findings.length, injectionsIgnored: injections.length });
    return { exitCode: 0, runId: rec.runId, traceFile: rec.traceFile, label, reviewFile, message: `Run complete. Label: ${label}. ${findings.length} finding(s), ${injections.length} injection attempt(s) ignored.` };
  } catch (err) {
    if (err instanceof HaltedError) {
      return { exitCode: 2, runId: rec.runId, traceFile: rec.traceFile, message: "HALTED by kill switch. No further action was taken." };
    }
    if (err instanceof BlockedActionError) {
      return { exitCode: 5, runId: rec.runId, traceFile: rec.traceFile, message: err.message };
    }
    if (err instanceof ApprovalRequiredError) {
      return { exitCode: 3, runId: rec.runId, traceFile: rec.traceFile, message: err.message };
    }
    rec.record("error", "run_failed", { error: err instanceof Error ? err.message : String(err) });
    return { exitCode: 1, runId: rec.runId, traceFile: rec.traceFile, message: `Run failed: ${err instanceof Error ? err.message : String(err)}` };
  }
}
