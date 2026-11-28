import { spawn } from "child_process";
import * as fs from "fs";
import * as path from "path";
import type { Safety } from "./safety";
import { HaltedError } from "./safety";

export interface TestResult {
  ran: boolean; passed: boolean; exitCode: number | null;
  durationMs: number; outputTail: string; timedOut: boolean;
}

/**
 * Runs the test command inside the sandbox checkout. The kill switch is
 * polled while the child runs: if STOP appears mid-run, the child process is
 * KILLED (not allowed to finish) and the run halts - that is the kill switch
 * doing its job, and it is what the demo shows.
 */
export function runTests(sandboxDir: string, command: string, timeoutMs: number, safety: Safety): Promise<TestResult> {
  const started = Date.now();
  return new Promise((resolve, reject) => {
    const [cmd, ...args] = command.split(/\s+/);
    const child = spawn(cmd, args, { cwd: sandboxDir, shell: false, env: { ...process.env, CI: "1" } });
    let out = "";
    child.stdout.on("data", (d) => (out += d.toString()));
    child.stderr.on("data", (d) => (out += d.toString()));
    let timedOut = false;
    const killer = setTimeout(() => { timedOut = true; child.kill("SIGKILL"); }, timeoutMs);
    const watcher = setInterval(() => {
      if (safety.killSwitchEngaged()) {
        clearTimeout(killer); clearInterval(watcher);
        child.kill("SIGKILL");
        reject(new HaltedError());
      }
    }, 100);
    child.on("error", (err) => { clearTimeout(killer); clearInterval(watcher); reject(err); });
    child.on("close", (code) => {
      clearTimeout(killer); clearInterval(watcher);
      resolve({ ran: true, passed: code === 0 && !timedOut, exitCode: code, durationMs: Date.now() - started, outputTail: out.slice(-1500), timedOut });
    });
  });
}

/** Copy a fixture repo into the sandbox so tests never touch the original. */
export function prepareFixtureSandbox(fixtureRepo: string, sandboxDir: string): void {
  fs.rmSync(sandboxDir, { recursive: true, force: true });
  fs.mkdirSync(sandboxDir, { recursive: true });
  fs.cpSync(fixtureRepo, sandboxDir, { recursive: true });
}

export function sandboxPath(root: string, name: string): string {
  return path.join(root, "sandbox", name);
}
