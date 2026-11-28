"""F28 — Secret redaction.

Masks tokens, keys and credential assignments in any text or structure before
it is written to logs, traces, audit lines or review comments. Secret VALUES
are never written anywhere; only the fact that one was present.
"""
from __future__ import annotations

import re

MASK = "***REDACTED***"

_PATTERNS: list[tuple[re.Pattern, str]] = [
    # GitHub tokens
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), MASK),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), MASK),
    # AWS access key id
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AKIA" + MASK),
    # Private key blocks
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), MASK),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[^-]*", re.S), MASK),
    # Bearer / Authorization headers
    (re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 " + MASK),
    # OpenAI / Anthropic style keys
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"), MASK),
    # Google API keys
    (re.compile(r"\bAIza[A-Za-z0-9_-]{20,}\b"), MASK),
    # JWTs
    (re.compile(r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"), MASK),
    # Generic credential assignments: key = "value" / token: value
    (
        re.compile(
            r"(?i)\b(api[_-]?key|secret|token|password|passwd|pwd|client[_-]?secret|access[_-]?key)"
            r"(\s*[:=]\s*)['\"]?[^\s'\"]{6,}['\"]?"
        ),
        r"\1\2" + MASK,
    ),
]


def redact(text: str) -> str:
    if not text:
        return text
    out = text
    for pattern, repl in _PATTERNS:
        out = pattern.sub(repl, out)
    return out


def redact_obj(obj):
    """Recursively redact strings inside dicts/lists/tuples."""
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        return {k: redact_obj(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v) for v in obj]
    return obj
