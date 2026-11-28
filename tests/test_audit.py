"""F26 — audit chain: verify passes on a clean log, tampering is detected."""
import json

from sentry.safety.audit import AuditLog, verify


def test_chain_verifies(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    for i in range(5):
        log.append("r_1", "SCAN", "agent", "risk_scan", {"i": i}, result=f"step {i}")
    ok, bad, count = verify(path)
    assert ok and count == 5 and bad is None


def test_chain_continues_across_instances(tmp_path):
    path = tmp_path / "audit.jsonl"
    AuditLog(path).append("r_1", "FETCH", "agent", "get_pr", {})
    AuditLog(path).append("r_1", "SCAN", "agent", "risk_scan", {})
    ok, _bad, count = verify(path)
    assert ok and count == 2


def test_tampered_line_breaks_chain(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    for i in range(4):
        log.append("r_1", "SCAN", "agent", "risk_scan", {"i": i}, result=f"step {i}")
    lines = path.read_text().splitlines()
    rec = json.loads(lines[1])
    rec["result"] = "forged result"
    lines[1] = json.dumps(rec)
    path.write_text("\n".join(lines) + "\n")
    ok, bad, _count = verify(path)
    assert not ok and bad == 2


def test_deleted_line_breaks_chain(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    for i in range(4):
        log.append("r_1", "SCAN", "agent", "risk_scan", {"i": i})
    lines = path.read_text().splitlines()
    del lines[1]
    path.write_text("\n".join(lines) + "\n")
    ok, _bad, _count = verify(path)
    assert not ok


def test_secrets_are_redacted_in_audit(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    log.append("r_1", "FETCH", "agent", "get_pr",
               {"note": 'token was ghp_1234567890abcdefghijklmnopqrstuv'})
    content = path.read_text()
    assert "ghp_1234567890abcdefghijklmnopqrstuv" not in content
    ok, _bad, _count = verify(path)
    assert ok
