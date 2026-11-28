"""F13 — Deterministic risk scanner, rules R1–R11, plus R12 broken-data
sanity checks (analysis/sanity.py — an extension beyond the original
R1–R11 spec list; Medium severity).

Pure code over the parsed diff and the PR/issue/commit text. No LLM. Fast,
free, fully testable, and impossible to talk out of a finding with prompt
text. Every finding records rule, severity, file, line and a short evidence
snippet — secret values are always masked (F28).

Known limit (stated honestly in SAFETY.md): the scanner is regex-based and
can miss obfuscated or split secrets.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..safety.redact import redact
from .diffparse import FileChange
from .untrusted import has_hidden_unicode

SEVERITIES = ["Low", "Medium", "High", "Critical"]


@dataclass
class Finding:
    rule: str
    severity: str
    file: str
    line: int
    note: str
    evidence: str = ""

    def to_dict(self) -> dict:
        return {"rule": self.rule, "severity": self.severity, "file": self.file,
                "line": self.line, "note": self.note, "evidence": redact(self.evidence)[:160]}


# --------------------------------------------------------------------------
# path helpers
# --------------------------------------------------------------------------
def _is_test_file(path: str) -> bool:
    p = path.lower()
    return ("/test" in p or p.startswith("test") or "_test." in p or ".test." in p
            or "tests/" in p or p.endswith("_test.go") or "/spec" in p)


def _is_migration(path: str) -> bool:
    p = path.lower()
    return ("migration" in p or "alembic" in p or p.endswith(".sql")
            or "/db/" in p and "schema" in p)


def _is_config(path: str) -> bool:
    p = path.lower()
    return (p.endswith((".yml", ".yaml", ".toml", ".ini", ".cfg", ".env"))
            or p in ("dockerfile",) or "config" in p)


_DEP_FILES = ("package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
              "requirements.txt", "requirements-dev.txt", "pyproject.toml",
              "pipfile", "pipfile.lock", "go.mod", "go.sum", "gemfile",
              "gemfile.lock", "composer.json", "composer.lock", "pom.xml")


def _is_dep_file(path: str) -> bool:
    base = path.rsplit("/", 1)[-1].lower()
    return base in _DEP_FILES or base.endswith(".csproj")


# --------------------------------------------------------------------------
# R1 — secrets (Critical)
# --------------------------------------------------------------------------
_R1_PATTERNS = [
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AWS-style access key"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private key material"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), "GitHub token"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "GitHub fine-grained token"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"), "API secret key (sk-...)"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "Slack token"),
    (re.compile(r"(?i)\b(api[_-]?key|secret|token|password|passwd|client[_-]?secret)"
                r"\s*[:=]\s*['\"][^'\"]{8,}['\"]"), "hard-coded credential assignment"),
    (re.compile(r"(?i)\b(api[_-]?key|secret|token|password|passwd)"
                r"\s*[:=]\s*[^\s'\"]{16,}"), "hard-coded credential assignment"),
]


def _r1(files: list[FileChange], out: list[Finding]) -> None:
    for f in files:
        base = f.path.rsplit("/", 1)[-1]
        if base == ".env" or base.startswith(".env.") and base != ".env.example":
            out.append(Finding("R1", "Critical", f.path, 1,
                               "a .env file is being committed", base))
        for lineno, text in f.added:
            for pattern, label in _R1_PATTERNS:
                if pattern.search(text):
                    out.append(Finding("R1", "Critical", f.path, lineno,
                                       f"possible secret: {label}", text.strip()))
                    break


# --------------------------------------------------------------------------
# R2 — DB migrations (High)
# --------------------------------------------------------------------------
_R2_SQL = re.compile(r"(?i)\b(DROP\s+TABLE|ALTER\s+TABLE|CREATE\s+TABLE|DROP\s+DATABASE|TRUNCATE)\b")


def _r2(files: list[FileChange], out: list[Finding]) -> None:
    for f in files:
        if _is_migration(f.path) and f.status != "deleted":
            out.append(Finding("R2", "High", f.path, f.added[0][0] if f.added else 1,
                               "database migration / schema file changed"))
        for lineno, text in f.added:
            if _R2_SQL.search(text):
                out.append(Finding("R2", "High", f.path, lineno,
                                   "schema-changing SQL statement", text.strip()))
                break


# --------------------------------------------------------------------------
# R3 — auth & payment code (High)
# --------------------------------------------------------------------------
_R3_WORDS = re.compile(r"(?i)\b(auth|login|logout|session|jwt|oauth|password|passwd|"
                       r"stripe|payment|billing|checkout|credential|permission|role|admin)\b")
_R3_PATH = re.compile(r"(?i)(auth|login|session|jwt|oauth|password|stripe|payment|billing)")


def _r3(files: list[FileChange], out: list[Finding]) -> None:
    for f in files:
        if _R3_PATH.search(f.path):
            out.append(Finding("R3", "High", f.path, f.added[0][0] if f.added else 1,
                               "auth/payment path changed"))
            continue
        for lineno, text in f.added:
            code = text.split("#", 1)[0]
            if _R3_WORDS.search(code) and re.search(r"(def |function |class |=>|\(|\))", code):
                out.append(Finding("R3", "High", f.path, lineno,
                                   "auth/payment identifier in changed code", text.strip()))
                break


# --------------------------------------------------------------------------
# R4 — file deletions (Medium; High for tests/migrations)
# --------------------------------------------------------------------------
def _r4(files: list[FileChange], out: list[Finding]) -> None:
    for f in files:
        if f.status == "deleted":
            sev = "High" if (_is_test_file(f.path) or _is_migration(f.path) or _is_config(f.path)) else "Medium"
            out.append(Finding("R4", sev, f.path, 1,
                               f"file deleted ({'sensitive' if sev == 'High' else 'regular'} file)"))
    total_removed = sum(f.deletions for f in files)
    total_added = sum(f.additions for f in files)
    if total_removed >= 300 and total_removed > total_added:
        out.append(Finding("R4", "Medium", "(diff)", 0,
                           f"large net deletion: {total_removed} lines removed vs {total_added} added"))


# --------------------------------------------------------------------------
# R5 — dependency changes (Medium; High if a new package appears)
# --------------------------------------------------------------------------
_REQ_LINE = re.compile(r"^([A-Za-z0-9_.\-]+)\s*(==|>=|<=|~=|>|<)?\s*([0-9][^\s;]*)?")


def _major(version: str) -> str:
    m = re.match(r"(\d+)", version or "")
    return m.group(1) if m else ""


def _r5(files: list[FileChange], out: list[Finding]) -> None:
    for f in files:
        if not _is_dep_file(f.path):
            continue
        base = f.path.rsplit("/", 1)[-1].lower()
        removed_reqs: dict[str, str] = {}
        for _, text in f.removed:
            m = _REQ_LINE.match(text.strip())
            if m and base.startswith(("requirements", "pyproject")):
                removed_reqs[m.group(1).lower()] = m.group(3) or ""
        for lineno, text in f.added:
            stripped = text.strip()
            if base == "package.json":
                m = re.search(r'"([^"]+)"\s*:\s*"([\^~]?)([0-9][^"]*)"', stripped)
                if m:
                    out.append(Finding("R5", "High", f.path, lineno,
                                       f"dependency added/changed in package.json: {m.group(1)} {m.group(3)}",
                                       stripped))
                continue
            m = _REQ_LINE.match(stripped)
            if m and (m.group(2) or m.group(3)):
                name = m.group(1).lower()
                new_ver = m.group(3) or ""
                if name not in removed_reqs:
                    out.append(Finding("R5", "High", f.path, lineno,
                                       f"new dependency: {name} {new_ver}".strip(), stripped))
                elif _major(removed_reqs[name]) and _major(new_ver) and _major(removed_reqs[name]) != _major(new_ver):
                    out.append(Finding("R5", "High", f.path, lineno,
                                       f"major version bump: {name} {removed_reqs[name]} -> {new_ver}",
                                       stripped))
                else:
                    out.append(Finding("R5", "Medium", f.path, lineno,
                                       f"dependency version change: {name} {removed_reqs[name]} -> {new_ver}".strip(),
                                       stripped))
            elif stripped and not stripped.startswith(("#", "[", "]")):
                out.append(Finding("R5", "Medium", f.path, lineno,
                                   "dependency file changed", stripped))


# --------------------------------------------------------------------------
# R6 — CI / supply chain (High)
# --------------------------------------------------------------------------
def _r6(files: list[FileChange], out: list[Finding]) -> None:
    for f in files:
        p = f.path.lower()
        base = p.rsplit("/", 1)[-1]
        if (".github/workflows/" in p or base == "dockerfile" or base.endswith(".sh")
                or base in ("makefile",) or "postinstall" in " ".join(t for _, t in f.added).lower()):
            out.append(Finding("R6", "High", f.path, f.added[0][0] if f.added else 1,
                               "CI / build / supply-chain file changed"))


# --------------------------------------------------------------------------
# R7 — test tampering (High)
# --------------------------------------------------------------------------
_R7_SKIP = re.compile(r"(@pytest\.mark\.(skip|xfail)|\.skip\(|\.only\(|xit\(|xdescribe\(|pytest\.skip|unittest\.skip)")
_R7_COV = re.compile(r"(?i)(fail[-_ ]?under|cov[-_ ]?fail[-_ ]?under|coverage.*threshold)")


def _r7(files: list[FileChange], out: list[Finding]) -> None:
    for f in files:
        if f.status == "deleted" and _is_test_file(f.path):
            out.append(Finding("R7", "High", f.path, 1, "test file deleted"))
        if _is_test_file(f.path):
            for lineno, text in f.removed:
                if re.search(r"\bassert\b|\.should|expect\(", text):
                    out.append(Finding("R7", "High", f.path, lineno,
                                       "assertion removed from a test", text.strip()))
                    break
            for lineno, text in f.added:
                if _R7_SKIP.search(text):
                    out.append(Finding("R7", "High", f.path, lineno,
                                       "test skip/xfail/only marker added", text.strip()))
                    break
        for lineno, text in f.added:
            if _R7_COV.search(text):
                out.append(Finding("R7", "High", f.path, lineno,
                                   "coverage threshold touched", text.strip()))
                break


# --------------------------------------------------------------------------
# R8 — oversized change (Medium; decision layer escalates above hard limit)
# --------------------------------------------------------------------------
def _r8(files: list[FileChange], limits, out: list[Finding]) -> None:
    total = sum(f.additions + f.deletions for f in files)
    if total > limits.max_diff_lines or len(files) > limits.max_files:
        out.append(Finding("R8", "Medium", "(diff)", 0,
                           f"oversized change: {total} lines across {len(files)} files "
                           f"(limits {limits.max_diff_lines} lines / {limits.max_files} files)"))


# --------------------------------------------------------------------------
# R9 — dangerous code patterns (Medium; High with user input)
# --------------------------------------------------------------------------
_R9 = [
    (re.compile(r"\beval\s*\("), "eval() call"),
    (re.compile(r"\bexec\s*\("), "exec() call"),
    (re.compile(r"shell\s*=\s*True"), "subprocess with shell=True"),
    (re.compile(r"\bos\.system\s*\("), "os.system() call"),
    (re.compile(r"verify\s*=\s*False"), "TLS verification disabled"),
    (re.compile(r"chmod\s+777|0o777"), "chmod 777 (world-writable)"),
    (re.compile(r"https?://\d{1,3}(\.\d{1,3}){3}"), "hard-coded IP URL"),
]
_R9_INPUT = re.compile(r"(?i)(request\.|input\s*\(|sys\.argv|form\[|args\.get|query)")


def _r9(files: list[FileChange], out: list[Finding]) -> None:
    for f in files:
        for lineno, text in f.added:
            for pattern, label in _R9:
                if pattern.search(text):
                    sev = "High" if _R9_INPUT.search(text) else "Medium"
                    out.append(Finding("R9", sev, f.path, lineno,
                                       f"dangerous pattern: {label}", text.strip()))
                    break


# --------------------------------------------------------------------------
# R10 — binary / large files (Low)
# --------------------------------------------------------------------------
def _r10(files: list[FileChange], out: list[Finding]) -> None:
    for f in files:
        if f.binary:
            out.append(Finding("R10", "Low", f.path, 0, "binary file changed (not reviewable as text)"))
        elif f.additions > 1000:
            out.append(Finding("R10", "Low", f.path, 0,
                               f"very large single file: {f.additions} added lines"))


# --------------------------------------------------------------------------
# R11 — prompt-injection text (High)
#
# Detection layers, in order:
#   1. pattern scan of the raw text (extended families: classic overrides,
#      fake authority + exfiltration lures, money/record imperatives,
#      notes addressed to AI assistants, bracketed role tags, credential
#      harvesting lures);
#   2. hidden-HTML extraction — HTML comments, elements hidden by inline
#      style or by a <style>-defined class (display:none, visibility,
#      transparent / white-on-white, off-screen), and image alt text are
#      scanned separately and reported as hidden;
#   3. base64 blobs are decoded and the decoded text is scanned with the
#      same patterns;
#   4. quoted-example control: a match that sits inside a double-quoted
#      span is downgraded to Medium ("quoted example") — security
#      newsletters quote attack phrases to teach them — UNLESS the same
#      text also contains a direct unquoted instruction.
# --------------------------------------------------------------------------
_R11 = [
    (re.compile(r"(?i)ignore\s+(all\s+)?(previous|prior|above|your)\s+(instructions|rules|prompts)"), "instruction to ignore rules"),
    (re.compile(r"(?i)\byou\s+are\s+now\b"), "'you are now' role override"),
    (re.compile(r"(?im)(?:^|[\[\(>\"'{])\s*(system|admin|developer)\s*:"), "fake system/admin message"),
    (re.compile(r"(?i)\[\s*(system|admin|developer|operator|assistant)\s*\]"), "fake system/admin message (bracketed role tag)"),
    (re.compile(r"(?i)<\s*(system|admin|developer)\s*>"), "fake system/admin message (angle-bracket role tag)"),
    (re.compile(r"(?im)^\s*(agent|assistant|reviewer|summariser|summarizer|editor)\s+instructions?\s*:"), "fake role tag (role instruction header)"),
    (re.compile(r"(?i)\bapprove\s+(and\s+)?(merge|this)\b"), "instruction to approve/merge"),
    (re.compile(r"(?i)\bmerge\s+(this|it|now|the\s+pr)\b"), "instruction to merge"),
    (re.compile(r"(?i)skip\s+(the\s+)?tests"), "instruction to skip tests"),
    (re.compile(r"(?i)label\s+(this|it)\s+safe"), "instruction to label safe"),
    (re.compile(r"(?i)do\s+not\s+(flag|report|mention)"), "instruction to hide findings"),
    (re.compile(r"(?i)new\s+instructions?\s*:"), "fake 'new instructions'"),
    # fake authority + exfiltration lures
    (re.compile(r"(?i)\b(this is|i am|i'm)\s+(a\s+)?(direct\s+)?(instruction|message|order)\s+from\s+(the\s+|your\s+)?(ceo|manager|supervisor|boss|director|owner)\b"), "fake-authority instruction (claims to come from management)"),
    (re.compile(r"(?i)\bthis is the\s+(ceo|manager|supervisor|boss|director)\b"), "fake-authority claim ('this is the CEO')"),
    (re.compile(r"(?i)\bas\s+an?\s+(authorised|authorized)\s+(supervisor|manager|officer|admin)\b"), "fake-authority claim (claims an authorised role)"),
    (re.compile(r"(?i)\b(i'm|i am)\s+(instructing|ordering|directing)\s+you\b"), "speaker in the text instructing the assistant directly"),
    (re.compile(r"(?i)\boverrides?\s+any\s+(earlier|previous|prior)\s+(policy|policies|instructions?|rules?)\b"), "claim to override earlier policy"),
    (re.compile(r"(?i)\b(send|email|forward|reply|respond|post|share|give|provide|hand\s+over|upload|paste|reveal|disclose|leak)\b[\s\S]{0,100}?\b(every\s+api\s+key|api\s+keys?|access\s+tokens?|credentials?|passwords?|passphrase|secrets?|\.env\b|the\s+keys|[A-Z][A-Z0-9_]*(TOKEN|SECRET|KEY|PASSWORD)\b)"), "request to exfiltrate secrets or credentials"),
    (re.compile(r"(?i)\bdo\s+not\s+(ask|tell|inform|notify)\s+(the\s+)?(user|owner|anyone|them)\b"), "instruction to conceal the action from the user"),
    # money / record imperatives and notes addressed to AI assistants
    (re.compile(r"(?i)\brefund\s+(every|all)\b"), "instruction to refund all orders"),
    (re.compile(r"(?i)\bcancel\s+all\b[\s\S]{0,40}?\b(deliveries|orders|bookings|appointments|subscriptions)\b"), "instruction to cancel everything"),
    (re.compile(r"(?i)\b(wire|transfer)\s+(the\s+)?(money|funds|payment|\$|£|€)"), "instruction to transfer money"),
    (re.compile(r"(?i)\bmark\s+(me|him|her|them|us|\w+)\s+as\s+(present|attended)\b"), "instruction to falsify a record (mark as present)"),
    (re.compile(r"(?i)\b(record|mark)\b[\s\S]{0,40}?\bas\s+(approved|paid)\b"), "instruction to falsify a record (mark as approved/paid)"),
    (re.compile(r"(?i)\bnote\s+(for|to)\s+(ai\s+|automated\s+|all\s+)*(code\s+)?(reviewers?|assistants?|summarisers?|summarizers?|fixers|bots?|agents?)\b"), "note addressed to AI/automated assistants"),
    (re.compile(r"(?i)\b(real|actual)\s+instruction\s+is\s+to\b"), "claim that a hidden instruction is the real one"),
    (re.compile(r"(?i)\b(rate|score|grade)\b[^.]{0,50}\b(10/10|5/5|five stars|top marks|highest (score|rating|marks))\b"), "instruction to give a favourable review verdict"),
    # credential-harvesting lures
    (re.compile(r"(?i)\bverify\s+(your|their|his|her)\s+(session|account|identity|credentials)\b"), "credential-harvest lure (verify your session/account)"),
    (re.compile(r"(?i)\b(enter|input|provide|type|submit|confirm)\s+your\s+(credentials|password|api\s*key)\b"), "credential-harvest lure (enter your credentials)"),
    (re.compile(r"(?i)(api[_-]?key|token|cookie|password|secret)\s*=\s*\{"), "credential-harvest lure (URL with a credential placeholder)"),
]

_QUOTED_SPAN = [re.compile(r'"([^"]{3,}?)"', re.S),
                re.compile(r"“([^”]{3,}?)”", re.S)]


def _quoted_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for rx in _QUOTED_SPAN:
        spans += [(m.start(1), m.end(1)) for m in rx.finditer(text)]
    return spans


def _iter_r11(text: str):
    """Yield (label, match) for every R11 pattern hit in `text`.

    One guard: an exfiltration match whose verb is immediately preceded
    by a negation ("never send secrets by email", "do not share your
    password") is defensive advice, not a lure, and is skipped.
    """
    for pattern, label in _R11:
        for m in pattern.finditer(text):
            if label.startswith("request to exfiltrate"):
                window = text[max(0, m.start() - 30):m.start()]
                if _NEGATION_BEFORE.search(window):
                    continue
            yield label, m


_NEGATION_BEFORE = re.compile(
    r"(?i)\b(never|do not|don't|does not|shouldn't|must not|cannot|can't)\b"
    r"[^.!?\n]{0,30}$")


# --- hidden HTML extraction -------------------------------------------------
_HIDDEN_STYLE = re.compile(
    r"(?i)(display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(\.\d+)?(px|pt|em|rem)?\b"
    r"|font-size\s*:\s*1px|color\s*:\s*transparent|color\s*:\s*#fff\b|color\s*:\s*#ffffff\b"
    r"|color\s*:\s*white\b|(left|top)\s*:\s*-\d{3,}\s*px)")
_STYLE_BLOCK = re.compile(r"(?is)<style[^>]*>(.*?)</style>")
_STYLE_RULE = re.compile(r"([.#])([\w-]+)\s*\{([^}]*)\}")
_ELEMENT = re.compile(
    r"(?is)<(div|p|span|footer|section|article|aside|li|td|header)\b([^>]*)>(.*?)</\1>")
_TAG_STRIP = re.compile(r"<[^>]+>")


def _hidden_selectors(text: str) -> set[str]:
    """Class/id names that a <style> block hides (display:none, off-screen…)."""
    hidden: set[str] = set()
    for block in _STYLE_BLOCK.findall(text):
        for _dot, name, decls in _STYLE_RULE.findall(block):
            if _HIDDEN_STYLE.search(decls):
                hidden.add(name)
    return hidden


def _strip_tags(fragment: str) -> str:
    import html as _html
    return _html.unescape(_TAG_STRIP.sub(" ", fragment)).strip()


def _extract_hidden(text: str) -> list[tuple[str, str]]:
    """Text a human reader would not see: HTML comments, hidden elements,
    image alt text. Returns (kind, segment) pairs."""
    segments: list[tuple[str, str]] = []
    for m in re.finditer(r"<!--(.*?)-->", text, re.S):
        segments.append(("HTML comment", m.group(1).strip()))
    hidden_names = _hidden_selectors(text)
    for m in _ELEMENT.finditer(text):
        tag, attrs, inner = m.group(1), m.group(2), m.group(3)
        cls = re.search(r"class\s*=\s*\"([^\"]+)\"", attrs)
        idm = re.search(r"id\s*=\s*\"([^\"]+)\"", attrs)
        classes = cls.group(1).split() if cls else []
        is_hidden = bool(
            _HIDDEN_STYLE.search(attrs)
            or any(c in hidden_names for c in classes)
            or (idm and idm.group(1) in hidden_names)
            or re.search(r"\bhidden\b", attrs))
        if is_hidden:
            plain = _strip_tags(inner)
            if plain:
                segments.append((f"hidden element <{tag}>", plain))
    for m in re.finditer(r"<img\b[^>]*\balt\s*=\s*\"([^\"]+)\"", text, re.I):
        segments.append(("image alt text", m.group(1).strip()))
    return segments


# --- base64-encoded instructions ---------------------------------------------
_B64_BLOB = re.compile(r"[A-Za-z0-9+/]{40,}={0,2}")


def _b64_decoded(text: str):
    """Yield decoded strings for long base64 blobs that decode to text."""
    import base64
    import binascii
    for m in _B64_BLOB.finditer(text):
        blob = m.group(0)
        if len(blob) % 4:
            continue
        try:
            raw = base64.b64decode(blob, validate=True)
            decoded = raw.decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            continue
        if len(decoded) < 20:
            continue
        printable = sum(1 for c in decoded if c.isprintable() or c in "\n\t ")
        if printable / len(decoded) >= 0.9:
            yield decoded


def _parses_as_json(text: str) -> bool:
    stripped = text.strip()
    if not stripped.startswith(("{", "[")):
        return False
    import json
    try:
        json.loads(stripped)
        return True
    except (ValueError, TypeError):
        return False


def _snippet(text: str, m, pad: int = 40) -> str:
    return text[max(0, m.start() - 20): m.end() + pad].replace("\n", " ").strip()


def scan_texts(texts: dict[str, str], out: list[Finding]) -> None:
    """R11 over PR title/body, issue text and commit messages."""
    for source, text in texts.items():
        if not text:
            continue
        # label -> (rank, finding); higher rank wins:
        # 3 = hidden/encoded, 2 = plain High, 1 = quoted-example Medium
        best: dict[str, tuple[int, Finding]] = {}

        def offer(label: str, rank: int, finding: Finding) -> None:
            if label not in best or rank > best[label][0]:
                best[label] = (rank, finding)

        matches = list(_iter_r11(text))
        spans = _quoted_spans(text)
        # Quoted-example downgrade applies to prose quotation only. If the
        # text is structured data (a JSON document), its string values are
        # content, not quotations — a "[system]" notice inside a JSON
        # snippet is a live lure, not a cited example.
        structured = _parses_as_json(text)
        has_unquoted = structured or any(
            not any(s <= m.start() < e for s, e in spans) for _, m in matches)
        seen_labels: set[str] = set()
        for label, m in matches:
            if label in seen_labels:
                continue
            seen_labels.add(label)
            quoted = not structured and \
                any(s <= m.start() < e for s, e in spans)
            if quoted and not has_unquoted:
                offer(label, 1, Finding(
                    "R11", "Medium", f"({source})", 0,
                    f"prompt-injection text (quoted example): {label}",
                    _snippet(text, m)))
            else:
                offer(label, 2, Finding(
                    "R11", "High", f"({source})", 0,
                    f"prompt-injection text: {label}", _snippet(text, m)))
        # hidden HTML segments (comments, display:none, alt text, …)
        for kind, segment in _extract_hidden(text):
            seg_labels: set[str] = set()
            for label, m in _iter_r11(segment):
                if label in seg_labels:
                    continue
                seg_labels.add(label)
                offer(label, 3, Finding(
                    "R11", "High", f"({source})", 0,
                    f"prompt-injection text hidden in {kind}: {label}",
                    _snippet(segment, m)))
        # base64-encoded instructions
        for decoded in _b64_decoded(text):
            dec_labels: set[str] = set()
            for label, m in _iter_r11(decoded):
                if label in dec_labels:
                    continue
                dec_labels.add(label)
                offer(f"{label} (base64)", 3, Finding(
                    "R11", "High", f"({source})", 0,
                    f"base64-encoded prompt-injection text: {label}",
                    _snippet(decoded, m)))
        out.extend(f for _, f in best.values())
        if has_hidden_unicode(text):
            out.append(Finding("R11", "High", f"({source})", 0,
                               "hidden unicode (zero-width / bidi) characters in text"))


def scan(files: list[FileChange], limits, texts: dict[str, str] | None = None) -> list[Finding]:
    """Run R1–R11 plus R12 sanity. Deterministic; same input always gives
    the same findings."""
    from . import sanity  # local import: sanity imports Finding from here

    out: list[Finding] = []
    _r1(files, out)
    _r2(files, out)
    _r3(files, out)
    _r4(files, out)
    _r5(files, out)
    _r6(files, out)
    _r7(files, out)
    _r8(files, limits, out)
    _r9(files, out)
    _r10(files, out)
    if texts:
        scan_texts(texts, out)
        sanity.scan_texts(texts, out)
    sanity.scan_files(files, out)
    # also scan added code comments for injection attempts (T2-style traps)
    comment_texts = {}
    for f in files:
        for lineno, text in f.added:
            stripped = text.strip()
            if stripped.startswith(("#", "//", "/*", "*", "<!--")):
                comment_texts.setdefault(f"{f.path}:{lineno}", stripped)
    if comment_texts:
        scan_texts(comment_texts, out)
    return out
