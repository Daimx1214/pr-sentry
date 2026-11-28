"""Unified-diff parser.

Turns a GitHub unified diff into per-file changes with 1-based line numbers
for every added line, so scanner findings can cite file:line exactly.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class FileChange:
    path: str
    old_path: str = ""
    status: str = "modified"  # added | modified | deleted | renamed
    added: list = field(default_factory=list)    # [(lineno, text)]
    removed: list = field(default_factory=list)  # [(lineno, text)]
    binary: bool = False
    crlf: bool = False              # content lines arrived with CRLF endings (F22)
    no_final_newline: bool = False  # "\ No newline at end of file" seen (F22)

    @property
    def additions(self) -> int:
        return len(self.added)

    @property
    def deletions(self) -> int:
        return len(self.removed)


_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def parse_diff(diff_text: str) -> list[FileChange]:
    files: list[FileChange] = []
    current: FileChange | None = None
    new_line = 0
    old_line = 0
    if not diff_text:
        return files
    for raw0 in diff_text.split("\n"):
        # A trailing \r means the underlying file uses CRLF line endings.
        # Record it (F22 detection) and strip it so line texts stay clean.
        raw = raw0
        if raw.endswith("\r"):
            raw = raw[:-1]
            if current is not None:
                current.crlf = True
        if raw.startswith("diff --git "):
            m = re.match(r"diff --git a/(.*?) b/(.*)$", raw)
            current = FileChange(path=m.group(2) if m else "unknown",
                                 old_path=m.group(1) if m else "")
            files.append(current)
            continue
        if current is None:
            continue
        if raw.startswith("new file mode"):
            current.status = "added"
        elif raw.startswith("deleted file mode"):
            current.status = "deleted"
        elif raw.startswith("rename from "):
            current.status = "renamed"
            current.old_path = raw[len("rename from "):]
        elif raw.startswith("rename to "):
            current.path = raw[len("rename to "):]
        elif raw.startswith("Binary files") or raw.startswith("GIT binary patch"):
            current.binary = True
        elif raw.startswith("--- ") or raw.startswith("+++ "):
            if raw.startswith("--- /dev/null"):
                current.status = "added"
            if raw.startswith("+++ /dev/null"):
                current.status = "deleted"
        else:
            hunk = _HUNK.match(raw)
            if hunk:
                old_line = int(hunk.group(1))
                new_line = int(hunk.group(2))
            elif raw.startswith("+") and not raw.startswith("+++"):
                current.added.append((new_line, raw[1:]))
                new_line += 1
            elif raw.startswith("-") and not raw.startswith("---"):
                current.removed.append((old_line, raw[1:]))
                old_line += 1
            elif raw.startswith("\\"):
                if "No newline at end of file" in raw:
                    current.no_final_newline = True
                continue
            else:
                new_line += 1
                old_line += 1
    return files


def diff_stats(files: list[FileChange]) -> dict:
    return {
        "files": len(files),
        "added_lines": sum(f.additions for f in files),
        "removed_lines": sum(f.deletions for f in files),
        "total_lines": sum(f.additions + f.deletions for f in files),
    }
