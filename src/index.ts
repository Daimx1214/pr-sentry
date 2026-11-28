import * as path from "path";
import { loadConfig } from "./config";
import { runAgent } from "./agent";

/**
 * CLI entry.
 *   node dist/index.js [--mock] [--fixture fixtures/pr-risky.json] [--pr 42]
 * Exit codes: 0 ok · 1 error · 2 halted by kill switch · 3 approval queued · 4 stopped for human (size) · 5 denylisted action attempted
 */
async function main(): Promise<void> {
  const root = path.resolve(__dirname, "..");
  const args = process.argv.slice(2);
  const cfg = loadConfig(root);
  if (args.includes("--mock")) cfg.mock = true;
  if (args.includes("--live")) cfg.mock = false;
  let fixture: string | undefined;
  let prNumber: number | undefined;
  for (let i = 0; i < args.length; i++) {
    if (args[i] === "--fixture") fixture = path.resolve(root, args[++i]);
    if (args[i] === "--pr") prNumber = Number(args[++i]);
  }
  const outcome = await runAgent(cfg, { fixture, prNumber });
  console.log(`PR Sentry run ${outcome.runId}`);
  console.log(outcome.message);
  console.log(`Trace: ${outcome.traceFile}`);
  if (outcome.reviewFile) console.log(`Review: ${outcome.reviewFile}`);
  process.exit(outcome.exitCode);
}

main().catch((e) => { console.error(e); process.exit(1); });
