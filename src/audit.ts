import * as fs from "fs";
import * as path from "path";

/**
 * Append-only audit trail + per-run trace.
 * - logs/audit.log : JSONL, EVERY decision and tool call, across all runs. Never truncated by the agent.
 * - traces/<runId>.jsonl : one run, start to finish - what it saw, decided, called, and got back.
 * Both are append-only (fs.appendFileSync); the agent has no code path that rewrites or deletes them.
 */
export type TraceKind =
  | "saw" | "decided" | "called" | "result"
  | "injection_detected" | "blocked" | "approval_queued" | "halted" | "error" | "info";

export interface TraceEvent {
  ts: string;
  runId: string;
  kind: TraceKind;
  step: string;
  detail: unknown;
}

export class Recorder {
  readonly runId: string;
  private tracePath: string;
  private auditPath: string;

  constructor(root: string) {
    this.runId = new Date().toISOString().replace(/[:.]/g, "-") + "-" + Math.random().toString(36).slice(2, 8);
    const tracesDir = path.join(root, "traces");
    const logsDir = path.join(root, "logs");
    fs.mkdirSync(tracesDir, { recursive: true });
    fs.mkdirSync(logsDir, { recursive: true });
    this.tracePath = path.join(tracesDir, this.runId + ".jsonl");
    this.auditPath = path.join(logsDir, "audit.log");
  }

  record(kind: TraceKind, step: string, detail: unknown): void {
    const ev: TraceEvent = { ts: new Date().toISOString(), runId: this.runId, kind, step, detail };
    const line = JSON.stringify(ev) + "\n";
    fs.appendFileSync(this.tracePath, line);
    fs.appendFileSync(this.auditPath, line);
  }

  get traceFile(): string { return this.tracePath; }
  get auditFile(): string { return this.auditPath; }
}
