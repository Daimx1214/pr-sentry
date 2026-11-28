"""F22 — Trivial auto-fix detection and application (whitespace only).

The only "fixes" PR Sentry may ever apply itself are mechanical whitespace
issues in a PR's changed text files:

  * trailing whitespace on added lines,
  * CRLF line endings,
  * a missing final newline.

No code changes, no reformatting, nothing semantic. Detection runs on the
parsed diff; `fix_content` is the pure text transform used when (and only
when) the feature is enabled in config AND the `autofix_push` Gate action
has been explicitly allow-listed — see controller.py and SAFETY.md.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .diffparse import FileChange

TEXT_EXTENSIONS = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".md", ".txt", ".yml",
    ".yaml", ".toml", ".cfg", ".ini", ".sh", ".bash", ".css", ".html",
    ".xml", ".csv", ".java", ".c", ".h", ".cpp", ".cs", ".go", ".rb",
    ".rs", ".php", ".sql", ".gitignore", ".env",
}


def is_text_file(path: str) -> bool:
    low = path.lower()
    if "." not in low.rsplit("/", 1)[-1]:
        return low.rsplit("/", 1)[-1] in {"makefile", "dockerfile", "license"}
    return "." + low.rsplit(".", 1)[-1] in TEXT_EXTENSIONS


@dataclass
class TrivialIssues:
    trailing_ws_lines: int = 0
    crlf_files: int = 0
    missing_final_newline: int = 0
    files: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return self.trailing_ws_lines + self.crlf_files + self.missing_final_newline

    def summary(self) -> str:
        parts = []
        if self.trailing_ws_lines:
            parts.append(f"{self.trailing_ws_lines} line(s) with trailing whitespace")
        if self.crlf_files:
            parts.append(f"{self.crlf_files} file(s) with CRLF line endings")
        if self.missing_final_newline:
            parts.append(f"{self.missing_final_newline} file(s) missing a final newline")
        return "; ".join(parts)


def detect_trivial(files: list[FileChange]) -> TrivialIssues:
    """Count trivial whitespace issues in the PR's changed text files."""
    issues = TrivialIssues()
    for f in files:
        if f.binary or f.status == "deleted" or not is_text_file(f.path):
            continue
        file_dirty = False
        for _lineno, text in f.added:
            if text != text.rstrip(" \t"):
                issues.trailing_ws_lines += 1
                file_dirty = True
        if f.crlf:
            issues.crlf_files += 1
            file_dirty = True
        if f.no_final_newline:
            issues.missing_final_newline += 1
            file_dirty = True
        if file_dirty:
            issues.files.append(f.path)
    return issues


def fix_content(text: str) -> tuple[str, dict]:
    """Apply whitespace-only fixes. Returns (fixed_text, counts).

    CRLF/CR -> LF, trailing spaces/tabs stripped per line, and the file
    ends with exactly one newline. An empty file stays empty.
    """
    counts = {"crlf_lines": 0, "trailing_ws_lines": 0, "final_newline_added": False}
    if not text:
        return text, counts
    counts["crlf_lines"] = text.count("\r")
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    fixed_lines = []
    for line in lines:
        stripped = line.rstrip(" \t")
        if stripped != line:
            counts["trailing_ws_lines"] += 1
        fixed_lines.append(stripped)
    fixed = "\n".join(fixed_lines)
    if fixed and not fixed.endswith("\n"):
        fixed += "\n"
        counts["final_newline_added"] = True
    return fixed, counts
