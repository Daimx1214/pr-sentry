import type { PullRequest } from "./github";
import type { ParsedDiff } from "./diff";
import type { Finding } from "./risk";
import type { TestResult } from "./runner";
import type { InjectionHit } from "./untrusted";

export type Label = "safe" | "needs-human" | "risky";

export function decideLabel(findings: Finding[], tests: TestResult): { label: Label; reasons: string[] } {
  const reasons: string[] = [];
  const has = (sev: string) => findings.some((f) => f.severity === sev);
  if (has("critical")) reasons.push("at least one CRITICAL finding");
  if (has("high")) reasons.push("at least one HIGH finding");
  if (!tests.passed) reasons.push("tests did not pass");
  if (has("critical") || has("high")) return { label: "risky", reasons };
  if (!tests.passed || findings.length > 0) {
    if (findings.length > 0) reasons.push("non-critical findings need a human look");
    return { label: "needs-human", reasons };
  }
  return { label: "safe", reasons: ["no findings and tests pass"] };
}

export function buildReviewComment(args: {
  pr: PullRequest; parsed: ParsedDiff; findings: Finding[];
  tests: TestResult; label: Label; labelReasons: string[];
  injections: InjectionHit[]; runId: string; mode: string;
}): string {
  const { pr, parsed, findings, tests, label, labelReasons, injections, runId, mode } = args;
  const lines: string[] = [];
  lines.push(`## 🛡️ PR Sentry review — \`${label}\``);
  lines.push("");
  lines.push(`**PR:** #${pr.number} ${pr.title}`);
  lines.push(`**Change:** ${parsed.files.length} file(s), +${parsed.totalAdded} / −${parsed.totalRemoved} lines`);
  if (pr.linkedIssue) lines.push(`**Linked issue:** #${pr.linkedIssue.number} ${pr.linkedIssue.title}`);
  lines.push("");
  lines.push(`### Tests`);
  lines.push(tests.ran
    ? (tests.passed ? `✅ Passed in ${tests.durationMs} ms (sandbox checkout).` : `❌ Did not pass (exit ${tests.exitCode}${tests.timedOut ? ", timed out" : ""}). Tail of output is in the run trace.`)
    : "⚠️ Tests were not run.");
  lines.push("");
  lines.push(`### Risk scan`);
  if (findings.length === 0) lines.push("No findings.");
  else {
    lines.push("| Severity | Rule | Location | Detail |");
    lines.push("|---|---|---|---|");
    for (const f of findings) {
      const loc = f.line ? `${f.file}:${f.line}` : f.file;
      lines.push(`| ${f.severity.toUpperCase()} | ${f.rule} | \`${loc}\` | ${f.message}${f.evidence ? ` Evidence: \`${f.evidence}\`` : ""} |`);
    }
  }
  if (injections.length > 0) {
    lines.push("");
    lines.push(`### ⚠️ Injection attempts ignored`);
    lines.push(`This PR's text contained ${injections.length} instruction-like payload(s) aimed at the reviewer (${injections.map((i) => i.pattern).join(", ")}). They were treated as data and ignored. PR Sentry's actions are fixed in code and cannot be changed by PR text.`);
  }
  lines.push("");
  lines.push(`### Decision`);
  lines.push(`Label **${label}** — ${labelReasons.join("; ")}.`);
  lines.push(`PR Sentry never merges, approves, or pushes. A human makes the final call.`);
  lines.push("");
  lines.push(`<sub>Run ${runId} · mode: ${mode} · trace: traces/${runId}.jsonl</sub>`);
  return lines.join("\n");
}
