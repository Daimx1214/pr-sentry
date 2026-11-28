import * as fs from "fs";
import * as path from "path";
import type { Config } from "./config";
import type { Recorder } from "./audit";

/**
 * SAFETY LAYER - enforced in code, in the tool layer, never in a prompt.
 *
 * ALLOWLIST: actions the agent may take on its own.
 * DENYLIST:  actions that are refused unconditionally, even if a human-looking
 *            instruction inside a PR asks for them. There is no code path from
 *            the agent to these actions at all.
 * Anything in neither list goes to the APPROVAL GATE: it is queued to
 * approvals/<id>.json, logged, and the agent stops cleanly (exit code 3).
 */
export const ALLOWLIST = [
  "read_pr", "read_diff", "read_issue",
  "checkout_sandbox", "run_tests",
  "post_comment", "apply_label",
  "write_review_file", "write_trace",
] as const;

export const DENYLIST = [
  "merge_pr", "approve_pr", "force_push", "push_branch",
  "delete_branch", "delete_file_remote", "close_pr",
  "edit_permissions", "spend_money", "send_email",
] as const;

export type Action = string;

export class HaltedError extends Error {
  constructor() { super("Kill switch engaged - agent halted before its next action."); this.name = "HaltedError"; }
}
export class BlockedActionError extends Error {
  constructor(action: string) { super(`Action "${action}" is on the denylist and is refused in code.`); this.name = "BlockedActionError"; }
}
export class ApprovalRequiredError extends Error {
  readonly approvalFile: string;
  constructor(action: string, approvalFile: string) {
    super(`Action "${action}" is outside the allowlist and was queued for human approval at ${approvalFile}. Agent stopped cleanly.`);
    this.name = "ApprovalRequiredError";
    this.approvalFile = approvalFile;
  }
}

export class Safety {
  constructor(private cfg: Config, private rec: Recorder) {}

  /** Kill switch: STOP file on disk OR PR_SENTRY_HALT=1. Checked before EVERY action. */
  killSwitchEngaged(): boolean {
    return this.cfg.haltEnv || fs.existsSync(this.cfg.killSwitchFile);
  }

  private assertNotHalted(step: string): void {
    if (this.killSwitchEngaged()) {
      this.rec.record("halted", step, { reason: "kill_switch", stopFile: this.cfg.killSwitchFile });
      throw new HaltedError();
    }
  }

  /**
   * The single gate every tool call passes through.
   * Order matters: kill switch first, denylist second, allowlist third, approval gate last.
   */
  guard(action: Action, step: string, context?: unknown): void {
    this.assertNotHalted(step);
    if ((DENYLIST as readonly string[]).includes(action)) {
      this.rec.record("blocked", step, { action, reason: "denylist", context });
      throw new BlockedActionError(action);
    }
    if ((ALLOWLIST as readonly string[]).includes(action)) {
      this.rec.record("called", step, { action, context });
      return;
    }
    // Approval gate: queue it, log it, stop cleanly.
    const dir = path.join(this.cfg.root, "approvals");
    fs.mkdirSync(dir, { recursive: true });
    const file = path.join(dir, `${Date.now()}-${action}.json`);
    fs.writeFileSync(file, JSON.stringify({
      action, step, context: context ?? null,
      queuedAt: new Date().toISOString(), runId: this.rec.runId,
      howToApprove: "A human reviews this file. PR Sentry v1 never executes queued actions itself.",
    }, null, 2));
    this.rec.record("approval_queued", step, { action, approvalFile: file, context });
    throw new ApprovalRequiredError(action, file);
  }
}
