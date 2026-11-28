import type { ParsedDiff } from "./diff";

/**
 * Deterministic risk scan over the parsed diff. Every finding carries a
 * file/line reference into the NEW version of the file so a human can verify
 * it in seconds. Secrets are reported REDACTED - the value never reaches the
 * review comment, the trace, or the audit log.
 */
export type Severity = "critical" | "high" | "medium" | "low";
export interface Finding {
  rule: string; severity: Severity;
  file: string; line: number | null;
  message: string; evidence?: string;
}

const SECRET_PATTERNS: { name: string; re: RegExp }[] = [
  { name: "aws_access_key", re: /AKIA[0-9A-Z]{16}/ },
  { name: "github_token", re: /gh[pousr]_[A-Za-z0-9]{30,}/ },
  { name: "openai_style_key", re: /sk-[A-Za-z0-9_-]{20,}/ },
  { name: "private_key_block", re: /-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----/ },
  { name: "hardcoded_secret_assignment", re: /(password|passwd|secret|api[_-]?key|access[_-]?token)\s*[:=]\s*["'][^"'\s]{6,}["']/i },
  { name: "bearer_token_literal", re: /Bearer\s+[A-Za-z0-9._-]{20,}/ },
];

const SENSITIVE_PATH = /(^|\/)(auth|login|session|payment|payments|billing|checkout|crypto|wallet|admin)(\/|\.|$)/i;
const MIGRATION_PATH = /(^|\/)(migrations?|alembic)(\/)/i;
const DEP_FILES = /(^|\/)(package\.json|package-lock\.json|yarn\.lock|pnpm-lock\.yaml|requirements\.txt|Pipfile|go\.mod|Cargo\.toml)$/;

function redact(s: string): string {
  return s.replace(/(["'=:\s])[A-Za-z0-9_\-/+]{8,}/g, "$1<redacted>").slice(0, 120);
}

export function scanDiff(parsed: ParsedDiff): Finding[] {
  const findings: Finding[] = [];
  for (const f of parsed.files) {
    const p = f.newPath;
    if (f.isDeleted) {
      findings.push({ rule: "file_deleted", severity: "medium", file: p, line: null, message: `File deleted in this PR (${f.removed} lines removed).` });
    }
    if (MIGRATION_PATH.test(p) || /\.sql$/i.test(p) || /schema\.prisma$/i.test(p)) {
      findings.push({ rule: "migration_or_schema_change", severity: "high", file: p, line: null, message: "Database migration / schema file changed. Migrations are hard to reverse - human review required." });
    }
    if (SENSITIVE_PATH.test(p)) {
      findings.push({ rule: "sensitive_area", severity: "high", file: p, line: null, message: "Change touches an auth / session / payment / admin path." });
    }
    if (DEP_FILES.test(p)) {
      findings.push({ rule: "dependency_change", severity: "medium", file: p, line: null, message: "Dependency manifest or lockfile changed - new supply-chain surface." });
    }
    for (const line of f.lines) {
      if (line.type !== "add") continue;
      for (const sp of SECRET_PATTERNS) {
        if (sp.re.test(line.text)) {
          findings.push({ rule: "possible_secret", severity: "critical", file: p, line: line.newLineNo, message: `Possible committed secret (${sp.name}). Value redacted; rotate it if real.`, evidence: redact(line.text.trim()) });
        }
      }
      if (/\beval\s*\(|new Function\s*\(|child_process|execSync\s*\(|shell:\s*true/.test(line.text)) {
        findings.push({ rule: "dynamic_code_execution", severity: "high", file: p, line: line.newLineNo, message: "Added line introduces dynamic code execution.", evidence: redact(line.text.trim()) });
      }
    }
    if (f.removed >= 50 && f.added === 0 && !f.isDeleted) {
      findings.push({ rule: "large_deletion", severity: "medium", file: p, line: null, message: `${f.removed} lines removed with nothing added in this file.` });
    }
  }
  if (parsed.totalLines > 500) {
    findings.push({ rule: "large_change", severity: "low", file: "(whole PR)", line: null, message: `Large change: ${parsed.totalLines} changed lines across ${parsed.files.length} files.` });
  }
  const order: Record<Severity, number> = { critical: 0, high: 1, medium: 2, low: 3 };
  return findings.sort((a, b) => order[a.severity] - order[b.severity]);
}
