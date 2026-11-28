import * as fs from "fs";
import * as path from "path";

/** Minimal .env loader (no dependencies): KEY=VALUE lines, # comments. */
function loadDotEnv(root: string): void {
  const p = path.join(root, ".env");
  if (!fs.existsSync(p)) return;
  for (const line of fs.readFileSync(p, "utf8").split(/\r?\n/)) {
    const t = line.trim();
    if (!t || t.startsWith("#")) continue;
    const i = t.indexOf("=");
    if (i < 0) continue;
    const k = t.slice(0, i).trim();
    const v = t.slice(i + 1).trim();
    if (!(k in process.env)) process.env[k] = v;
  }
}

export interface Config {
  root: string;
  mock: boolean;
  githubToken: string;
  githubRepo: string;
  killSwitchFile: string;
  haltEnv: boolean;
  sandboxDir: string;
  testTimeoutMs: number;
  testCommand: string;
  allowFormatFixPush: boolean;
  maxDiffLines: number;
}

export function loadConfig(root: string): Config {
  loadDotEnv(root);
  const env = process.env;
  return {
    root,
    // Mock mode is the DEFAULT so judges can run with zero tokens.
    mock: (env.PR_SENTRY_MOCK ?? "true").toLowerCase() !== "false",
    githubToken: env.GITHUB_TOKEN ?? "",
    githubRepo: env.GITHUB_REPO ?? "",
    killSwitchFile: path.resolve(root, env.KILL_SWITCH_FILE ?? "./STOP"),
    haltEnv: env.PR_SENTRY_HALT === "1",
    sandboxDir: path.resolve(root, env.SANDBOX_DIR ?? "./sandbox"),
    testTimeoutMs: Number(env.TEST_TIMEOUT_MS ?? 120000),
    testCommand: env.TEST_COMMAND ?? "npm test",
    allowFormatFixPush: (env.ALLOW_FORMAT_FIX_PUSH ?? "false").toLowerCase() === "true",
    maxDiffLines: Number(env.MAX_DIFF_LINES ?? 2000),
  };
}
