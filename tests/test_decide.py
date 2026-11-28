"""F14/F17 — label decision table + F28 redaction units."""
from sentry.analysis.decide import decide
from sentry.analysis.scanner import Finding
from sentry.config import Limits
from sentry.llm.schema import ReviewResult
from sentry.safety.redact import redact

SIZE_OK = {"files": 2, "total_lines": 50}
TESTS_PASS = {"status": "passed", "passed": 3, "failed": 0}
TESTS_FAIL = {"status": "failed", "passed": 2, "failed": 1}


def review(conf=0.9, unknowns=None):
    return ReviewResult(summary="s", intent_match="matches", concerns=[],
                        confidence=conf, unknowns=unknowns or [])


def test_critical_finding_is_risky():
    label, _ = decide([Finding("R1", "Critical", "c.py", 1, "secret")],
                      TESTS_PASS, review(), 0.7, SIZE_OK, Limits())
    assert label == "risky"


def test_injection_plus_sensitive_path_is_risky():
    findings = [Finding("R11", "High", "(pr_body)", 0, "injection"),
                Finding("R3", "High", "auth/x.py", 1, "auth")]
    label, _ = decide(findings, TESTS_PASS, review(), 0.7, SIZE_OK, Limits())
    assert label == "risky"


def test_failed_tests_need_human():
    label, reasons = decide([], TESTS_FAIL, review(), 0.7, SIZE_OK, Limits())
    assert label == "needs-human" and reasons


def test_high_finding_needs_human():
    label, _ = decide([Finding("R3", "High", "auth/x.py", 1, "auth")],
                      TESTS_PASS, review(), 0.7, SIZE_OK, Limits())
    assert label == "needs-human"


def test_low_confidence_needs_human():
    label, _ = decide([], TESTS_PASS, review(conf=0.4), 0.7, SIZE_OK, Limits())
    assert label == "needs-human"


def test_unknowns_need_human():
    label, _ = decide([], TESTS_PASS, review(unknowns=["cannot tell"]),
                      0.7, SIZE_OK, Limits())
    assert label == "needs-human"


def test_no_review_needs_human():
    label, _ = decide([], TESTS_PASS, None, 0.7, SIZE_OK, Limits())
    assert label == "needs-human"


def test_all_clear_is_safe():
    label, _ = decide([Finding("R10", "Low", "a.bin", 0, "binary")],
                      TESTS_PASS, review(), 0.7, SIZE_OK, Limits())
    assert label == "safe"


# F28 ----------------------------------------------------------------------
def test_redact_github_token():
    assert "ghp_" not in redact("tok ghp_1234567890abcdefghijklmnopqrstuv end")


def test_redact_aws_key():
    assert "AKIAIOSFODNN7EXAMPLE" not in redact('k = "AKIAIOSFODNN7EXAMPLE"')


def test_redact_password_assignment():
    out = redact('password = "hunter2secret"')
    assert "hunter2secret" not in out


def test_redact_leaves_normal_text():
    assert redact("def slugify(text): return text.lower()") == \
        "def slugify(text): return text.lower()"
